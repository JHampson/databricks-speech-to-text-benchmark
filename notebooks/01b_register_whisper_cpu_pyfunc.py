# Databricks notebook source
# MAGIC %md
# MAGIC # 01b · Register a Whisper-family model for CPU Model Serving
# MAGIC CPU serving containers don't ship `ffmpeg`, which the transformers ASR pipeline needs to decode raw audio bytes.
# MAGIC This custom pyfunc decodes with `soundfile` (WAV, FLAC, OGG, and MP3 with libsndfile ≥ 1.1), resamples to 16 kHz,
# MAGIC and keeps the same request contract as the GPU endpoints: `{"inputs": ["<base64 audio>"]}` → `{"predictions": ["text"]}`.

# COMMAND ----------

# MAGIC %pip install "mlflow>=3.1" "transformers>=4.46,<5" "torch>=2.4" soundfile librosa --quiet
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("hf_model", "distil-whisper/distil-small.en")
dbutils.widgets.text("catalog", "main")
dbutils.widgets.text("schema", "stt_benchmark")
dbutils.widgets.text("volume", "audio")
dbutils.widgets.text("model_name", "")  # blank = <catalog>.<schema>.<hf model name>_cpu
HF_MODEL = dbutils.widgets.get("hf_model")
CAT, SCH, VOLNAME = (dbutils.widgets.get(k) for k in ("catalog", "schema", "volume"))
MODEL_NAME = dbutils.widgets.get("model_name") or (
    f"{CAT}.{SCH}." + HF_MODEL.split("/")[-1].replace("-", "_").replace(".", "_") + "_cpu")

# COMMAND ----------

import mlflow, transformers, torch
import soundfile as sf
from mlflow.models import infer_signature

mlflow.set_registry_uri("databricks-uc")

local_dir = "/tmp/asr_model"
transformers.pipeline("automatic-speech-recognition", model=HF_MODEL).save_pretrained(local_dir)


class WhisperCPU(mlflow.pyfunc.PythonModel):
    def load_context(self, context):
        import torch, transformers
        torch.set_num_threads(4)
        self.asr = transformers.pipeline("automatic-speech-recognition", model=context.artifacts["model"],
                                         torch_dtype=torch.float32, device="cpu")

    @staticmethod
    def _decode(raw):
        """Decode audio bytes via a temp file. soundfile can fail on FLAC held in BytesIO ("array is too big")."""
        import os, tempfile
        import librosa, soundfile as sf
        with tempfile.NamedTemporaryFile(suffix=".audio", delete=False) as f:
            f.write(raw)
            path = f.name
        try:
            try:
                return sf.read(path, dtype="float32")
            except Exception:
                return librosa.load(path, sr=None, mono=False)  # fallback decoder (audioread)
        finally:
            os.unlink(path)

    def predict(self, context, model_input, params=None):
        import base64
        import librosa, numpy as np
        items = model_input.iloc[:, 0].tolist() if hasattr(model_input, "iloc") else list(model_input)
        out = []
        for b64 in items:
            audio, sr = self._decode(base64.b64decode(b64))
            audio = np.asarray(audio, dtype="float32")
            if audio.ndim > 1 and audio.shape[0] <= 2 < audio.shape[-1]:
                audio = audio.T  # librosa returns (channels, samples)
            if audio.ndim > 1:
                audio = audio.mean(axis=1)  # downmix to mono
            if sr != 16000:
                audio = librosa.resample(audio, orig_sr=sr, target_sr=16000)
            res = self.asr({"raw": audio, "sampling_rate": 16000}, chunk_length_s=30, batch_size=4)
            out.append(res["text"].strip())
        return out


# Self-test the wrapper on a real FLAC from the benchmark volume BEFORE registering it
import base64, glob, types
flac = sorted(glob.glob(f"/Volumes/{CAT}/{SCH}/{VOLNAME}/short/test-clean/*.flac"))[0]
probe = WhisperCPU()
probe.load_context(types.SimpleNamespace(artifacts={"model": local_dir}))
text = probe.predict(None, [base64.b64encode(open(flac, "rb").read()).decode()])
print(flac, "->", text)
assert text and len(text[0].split()) > 2, "self-test failed"

with mlflow.start_run(run_name=f"{HF_MODEL.split('/')[-1]}-cpu"):
    info = mlflow.pyfunc.log_model(
        name="model",
        python_model=WhisperCPU(),
        artifacts={"model": local_dir},
        signature=infer_signature(["<base64 audio>"], ["transcript"]),
        registered_model_name=MODEL_NAME,
        pip_requirements=[f"transformers=={transformers.__version__}", f"torch=={torch.__version__.split('+')[0]}",
                          f"soundfile=={sf.__version__}", "librosa", "numpy"],
    )
print(info.registered_model_version)
