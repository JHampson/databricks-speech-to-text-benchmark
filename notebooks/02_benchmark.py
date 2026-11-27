# Databricks notebook source
# MAGIC %md
# MAGIC # 02 · Speech-to-text benchmark
# MAGIC Runs the same audio through each option and stores hypotheses, latency, and token usage:
# MAGIC
# MAGIC | key | option |
# MAGIC |---|---|
# MAGIC | `whisper_v3` | `system.ai.whisper_large_v3` on GPU Model Serving |
# MAGIC | `whisper_turbo` | `whisper-large-v3-turbo` (registered in 01) on GPU Model Serving |
# MAGIC | `gemini_flash` / `gemini_flash_lite` | Gemini via Foundation Model APIs / AI Gateway |
# MAGIC | `ai_transcribe` | `ai_transcribe()` SQL AI Function |

# COMMAND ----------

# MAGIC %pip install jiwer whisper-normalizer soundfile --quiet
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "main")
dbutils.widgets.text("schema", "stt_benchmark")
dbutils.widgets.text("volume", "audio")
dbutils.widgets.text("reference_table", "reference")
dbutils.widgets.text("methods", "whisper_v3,whisper_v3_tuned,whisper_turbo,gemini_flash,gemini_flash_lite,ai_transcribe")
dbutils.widgets.text("long_limit", "whisper_v3:2")  # cap long files for slow methods, e.g. "whisper_v3:2"
dbutils.widgets.text("short_limit", "")  # cap short clips for slow methods, e.g. "distil_small_cpu:20"
dbutils.widgets.text("concurrency", "8")
dbutils.widgets.text("forms", "short,long")
dbutils.widgets.text("whisper_v3_endpoint", "stt-whisper-large-v3")
dbutils.widgets.text("whisper_v3_tuned_endpoint", "stt-whisper-large-v3-tuned")
dbutils.widgets.text("whisper_turbo_endpoint", "stt-whisper-large-v3-turbo")
dbutils.widgets.text("whisper_turbo_t4_endpoint", "stt-whisper-large-v3-turbo-t4")
dbutils.widgets.text("distil_small_cpu_endpoint", "stt-distil-small-cpu")
dbutils.widgets.text("gemini_flash_endpoint", "databricks-gemini-3-8-flash")
dbutils.widgets.text("gemini_flash_lite_endpoint", "databricks-gemini-3-1-flash-lite")

FQ = f"{dbutils.widgets.get('catalog')}.{dbutils.widgets.get('schema')}"
REF = dbutils.widgets.get("reference_table")
VOL = f"/Volumes/{dbutils.widgets.get('catalog')}/{dbutils.widgets.get('schema')}/{dbutils.widgets.get('volume')}"
METHODS = [m.strip() for m in dbutils.widgets.get("methods").split(",") if m.strip()]
CONCURRENCY = int(dbutils.widgets.get("concurrency"))
FORMS = [f for f in dbutils.widgets.get("forms").split(",") if f]
ENDPOINTS = {m: dbutils.widgets.get(f"{m}_endpoint") for m in ["whisper_v3", "whisper_v3_tuned", "whisper_turbo", "whisper_turbo_t4", "distil_small_cpu", "gemini_flash", "gemini_flash_lite"]}
LONG_LIMIT = {k: int(v) for k, v in (x.split(":") for x in dbutils.widgets.get("long_limit").split(",") if ":" in x)}
SHORT_LIMIT = {k: int(v) for k, v in (x.split(":") for x in dbutils.widgets.get("short_limit").split(",") if ":" in x)}

# COMMAND ----------

import base64, time, datetime as dt, random, concurrent.futures as cf
from databricks.sdk import WorkspaceClient

from databricks.sdk.config import Config
w = WorkspaceClient(config=Config(http_timeout_seconds=900))
refs = spark.table(f"{FQ}.{REF}").toPandas()

RETRYABLE = ("429", "RESOURCE_EXHAUSTED", "REQUEST_LIMIT_EXCEEDED", "TEMPORARILY_UNAVAILABLE",
             "500", "502", "503", "504", "INTERNAL_ERROR", "timed out", "Timeout")

def is_retryable(e):
    """Retry only throttling, 5xx, and timeouts. 4xx errors such as SAFETY blocks or bad input fail fast."""
    msg = f"{getattr(e, 'error_code', '')} {e}"
    return "BAD_REQUEST" not in msg and "INVALID_PARAMETER" not in msg and any(k in msg for k in RETRYABLE)

def invoke(endpoint, body, retries=6):
    """POST to a serving endpoint with exponential backoff on throttling and transient errors only."""
    for attempt in range(retries):
        try:
            return w.api_client.do("POST", f"/serving-endpoints/{endpoint}/invocations", body=body), attempt
        except Exception as e:
            if attempt == retries - 1 or not is_retryable(e):
                raise
            time.sleep(min(60, 2 ** attempt + random.random()))

def audio_b64(path):
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode()

# --- Whisper on Model Serving (MLflow transformers ASR flavor: base64 audio bytes in, text out)
import io
import numpy as np, soundfile as sf

def split_on_silence(path, max_s=30.0, search_s=5.0):
    """Cut audio into <=max_s chunks, placing each cut at the quietest 20 ms frame in the last search_s seconds."""
    audio, sr = sf.read(path, dtype="float32")
    frame, chunks, start = int(0.02 * sr), [], 0
    while len(audio) - start > max_s * sr:
        lo, hi = start + int((max_s - search_s) * sr), start + int(max_s * sr)
        win = audio[lo:hi]
        energy = np.convolve(win ** 2, np.ones(frame), "valid")
        cut = lo + int(np.argmin(energy)) + frame // 2
        chunks.append(audio[start:cut]); start = cut
    chunks.append(audio[start:])
    out = []
    for c in chunks:
        buf = io.BytesIO(); sf.write(buf, c, sr, format="FLAC")
        out.append(base64.b64encode(buf.getvalue()).decode())
    return out

def whisper_call(endpoint, client_chunking=False):
    def one(b64):
        resp, retries = invoke(endpoint, {"inputs": [b64]})
        pred = resp["predictions"]
        return (pred[0] if isinstance(pred, list) else pred).strip(), retries
    def call(row):
        if client_chunking and row.duration_s > 30:
            with cf.ThreadPoolExecutor(4) as ex:
                parts = list(ex.map(one, split_on_silence(row.path)))
            return {"hypothesis": " ".join(t for t, _ in parts), "retries": sum(r for _, r in parts)}
        text, retries = one(audio_b64(row.path))
        return {"hypothesis": text, "retries": retries}
    return call

# --- Gemini through the OpenAI-compatible chat API (audio passed as a `file` content part)
PROMPT = ("Transcribe this audio verbatim in English. Output only the transcript text, "
          "with no timestamps, speaker labels, or commentary.")

def gemini_call(endpoint):
    def call(row):
        body = {"messages": [{"role": "user", "content": [
            {"type": "text", "text": PROMPT},
            {"type": "file", "file": {"file_data": f"data:audio/flac;base64,{audio_b64(row.path)}",
                                      "filename": row.path.split("/")[-1]}}]}]}
        resp, retries = invoke(endpoint, body)
        content = resp["choices"][0]["message"]["content"]
        if isinstance(content, list):  # Gemini returns content parts
            content = "".join(p.get("text", "") for p in content if p.get("type") == "text")
        u = resp.get("usage", {})
        return {"hypothesis": content, "retries": retries, "prompt_tokens": u.get("prompt_tokens"),
                "completion_tokens": u.get("completion_tokens"), "audio_tokens": u.get("audio_input_tokens")}
    return call

CALLERS = {
    "whisper_v3": whisper_call(ENDPOINTS["whisper_v3"], client_chunking=True),  # system.ai model decodes long audio sequentially
    "whisper_v3_tuned": whisper_call(ENDPOINTS["whisper_v3_tuned"]),  # same weights, fp16 + server-side batched chunking
    "whisper_turbo": whisper_call(ENDPOINTS["whisper_turbo"]),
    "whisper_turbo_t4": whisper_call(ENDPOINTS["whisper_turbo_t4"]),  # same model on GPU_SMALL (1x T4)
    "distil_small_cpu": whisper_call(ENDPOINTS["distil_small_cpu"]),  # distil-small.en (166M) on CPU Small
    "gemini_flash": gemini_call(ENDPOINTS["gemini_flash"]),
    "gemini_flash_lite": gemini_call(ENDPOINTS["gemini_flash_lite"]),
}

# COMMAND ----------

def timed(fn, row):
    t0 = time.perf_counter()
    try:
        out = fn(row)
        out.update(ok=True, error=None)
    except Exception as e:
        out = {"hypothesis": None, "ok": False, "error": str(e)[:500]}
    out.update(id=row.id, latency_s=time.perf_counter() - t0)
    return out

def subset_rows(method, form):
    r = refs[refs.form == form].sort_values("id")
    limit = (LONG_LIMIT if form == "long" else SHORT_LIMIT).get(method)
    if not limit:
        return r
    # short: a fixed random sample across both subsets; long: the first N files
    return r.sample(limit, random_state=7).sort_values("id") if form == "short" else r.head(limit)

def run_endpoint_method(method, form):
    rows = list(subset_rows(method, form).itertuples())
    fn = CALLERS[method]
    timed(fn, rows[0])  # warm-up (scale-from-zero / cold caches); not recorded
    start = dt.datetime.utcnow(); t0 = time.perf_counter()
    with cf.ThreadPoolExecutor(CONCURRENCY) as ex:
        results = list(ex.map(lambda r: timed(fn, r), rows))
    return results, start, time.perf_counter() - t0

def run_ai_transcribe(form):
    start = dt.datetime.utcnow(); t0 = time.perf_counter()
    spark.sql(f"""
      CREATE OR REPLACE TABLE {FQ}._ai_transcribe_tmp AS
      SELECT r.id, ai_transcribe(f.content) AS result
      FROM {FQ}.{REF} r
      JOIN read_files('{VOL}/{form}/', format => 'binaryFile', recursiveFileLookup => true) f
        ON f.path = concat('dbfs:', r.path)
      WHERE r.form = '{form}'""")
    wall = time.perf_counter() - t0
    out = spark.sql(f"""
      SELECT id,
             array_join(transform(cast(result:response.segments AS ARRAY<VARIANT>), s -> s:text::string), ' ') AS hypothesis,
             result:error_message::string AS error
      FROM {FQ}._ai_transcribe_tmp""").toPandas()
    results = [{"id": r.id, "hypothesis": r.hypothesis, "ok": r.error is None, "error": r.error,
                "latency_s": None, "retries": 0} for r in out.itertuples()]
    return results, start, wall

# COMMAND ----------

import pandas as pd
from whisper_normalizer.english import EnglishTextNormalizer
import jiwer

norm = EnglishTextNormalizer()
RUN_TS = dt.datetime.utcnow()

def persist(method, form, results, start, wall, audio_s):
    """Score and append one method/form batch so partial progress survives a cancelled run."""
    p = pd.DataFrame([{"method": method, "form": form, **r} for r in results]).merge(
        refs[["id", "subset", "duration_s", "reference"]], on="id")
    p["ref_norm"] = p.reference.map(norm)
    p["hyp_norm"] = p.hypothesis.fillna("").map(norm)
    p["wer"] = [jiwer.wer(r, h) for r, h in zip(p.ref_norm, p.hyp_norm)]
    p["run_ts"] = RUN_TS
    for col in ["prompt_tokens", "completion_tokens", "audio_tokens", "retries", "latency_s"]:
        p[col] = p[col].astype("float64") if col in p else float("nan")
    spark.createDataFrame(p).write.mode("append").option("mergeSchema", "true").saveAsTable(f"{FQ}.predictions")
    run = pd.DataFrame([{"method": method, "form": form, "run_ts": RUN_TS, "start_utc": start,
                         "end_utc": start + dt.timedelta(seconds=wall), "wall_s": wall, "audio_s": audio_s,
                         "n": len(results), "concurrency": None if method == "ai_transcribe" else CONCURRENCY}])
    run["concurrency"] = run.concurrency.astype("float64")
    spark.createDataFrame(run).write.mode("append").option("mergeSchema", "true").saveAsTable(f"{FQ}.runs")
    return p

scored = []
for method in METHODS:
    for form in FORMS:
        results, start, wall = run_ai_transcribe(form) if method == "ai_transcribe" else run_endpoint_method(method, form)
        audio_s = refs[refs.id.isin([r["id"] for r in results])].duration_s.sum()
        scored.append(persist(method, form, results, start, wall, audio_s))
        print(f"{method:18s} {form:5s} n={len(results):3d} wall={wall:7.1f}s  RTFx={audio_s / wall:6.1f}  "
              f"errors={sum(not r['ok'] for r in results)}")
p = pd.concat(scored)

# COMMAND ----------

# Corpus-level WER (errors summed over all words, not averaged per file) by method / subset
summary = []
for (m, f, s), g in p[p.ok].groupby(["method", "form", "subset"]):
    if g.empty:
        continue  # every request failed; WER is undefined
    summary.append({"method": m, "form": f, "subset": s, "n": len(g),
                    "wer_pct": round(100 * jiwer.wer(list(g.ref_norm), list(g.hyp_norm)), 2),
                    "p50_latency_s": g.latency_s.median(), "p95_latency_s": g.latency_s.quantile(0.95)})
display(pd.DataFrame(summary))

# COMMAND ----------

# Failed requests, if any
failed = p[~p.ok][["method", "form", "id", "error"]]
print("no failed requests") if failed.empty else display(failed)
