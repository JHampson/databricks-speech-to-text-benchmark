# Databricks notebook source
# MAGIC %md
# MAGIC # 01 · Register Whisper large-v3-turbo in Unity Catalog
# MAGIC `system.ai` ships `whisper_large_v3`, but not the turbo variant. This notebook packages
# MAGIC `openai/whisper-large-v3-turbo` with the MLflow transformers flavor, using the same interface as the
# MAGIC `system.ai` model (audio bytes in, text out), so the same client code works against both endpoints.

# COMMAND ----------

# MAGIC %pip install "mlflow>=3.1" "transformers>=4.46,<5" "torch>=2.4" accelerate soundfile librosa --quiet
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("hf_model", "openai/whisper-large-v3-turbo")  # also used for openai/whisper-large-v3 (tuned packaging)
dbutils.widgets.text("catalog", "main")
dbutils.widgets.text("schema", "stt_benchmark")
dbutils.widgets.text("model_name", "")  # blank = <catalog>.<schema>.<hf model name>, e.g. ...whisper_large_v3_turbo
dbutils.widgets.text("device", "gpu")  # "gpu" -> fp16, batch 16; "cpu" -> fp32, batch 4
HF_MODEL = dbutils.widgets.get("hf_model")
ON_GPU = dbutils.widgets.get("device") == "gpu"
dbutils.widgets.text("batch_size", "")  # chunks decoded per forward pass; large-v3 needs <= 4 on a 24 GB A10G with concurrent long files
BATCH = int(dbutils.widgets.get("batch_size") or (16 if ON_GPU else 4))
MODEL_NAME = dbutils.widgets.get("model_name") or (
    f"{dbutils.widgets.get('catalog')}.{dbutils.widgets.get('schema')}."
    + HF_MODEL.split("/")[-1].replace("-", "_").replace(".", "_"))
print("Registering", HF_MODEL, "as", MODEL_NAME)

# COMMAND ----------

import mlflow, torch, transformers

mlflow.set_registry_uri("databricks-uc")

asr = transformers.pipeline(
    task="automatic-speech-recognition",
    model=HF_MODEL,
    torch_dtype=torch.float16 if ON_GPU else torch.float32,
)

# chunk_length_s turns on chunked long-form inference (>30 s audio); batch_size batches the chunks on the GPU.
inference_config = {"chunk_length_s": 30, "batch_size": BATCH}
if not HF_MODEL.endswith(".en"):  # English-only checkpoints reject language/task arguments
    inference_config["generate_kwargs"] = {"language": "en", "task": "transcribe"}

with mlflow.start_run(run_name=HF_MODEL.split("/")[-1]):
    info = mlflow.transformers.log_model(
        transformers_model=asr,
        name="model",
        task="automatic-speech-recognition",
        model_config=inference_config,
        registered_model_name=MODEL_NAME,
        pip_requirements=[
            f"transformers=={transformers.__version__}",
            f"torch=={torch.__version__.split('+')[0]}",
            "accelerate", "soundfile", "librosa",
        ],
    )
print(info.registered_model_version)
dbutils.notebook.exit(str(info.registered_model_version))
