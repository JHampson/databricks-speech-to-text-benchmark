# Databricks notebook source
# MAGIC %md
# MAGIC # 04 · Concurrency sweep: how many transcriptions at once?
# MAGIC Sends short clips at increasing client concurrency (1 → 64 in-flight requests) and records throughput, latency,
# MAGIC and throttling/error rates. **There are no retries**, so 429s and timeouts show up as errors instead of being hidden by backoff.
# MAGIC
# MAGIC `ai_transcribe` has no request concurrency to tune, so it's measured on batch size instead (200 vs 1,000 files).

# COMMAND ----------

# MAGIC %pip install soundfile --quiet
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "main")
dbutils.widgets.text("schema", "stt_benchmark")
dbutils.widgets.text("volume", "audio")
dbutils.widgets.text("reference_table", "reference")
dbutils.widgets.text("methods", "gemini_flash_lite,gemini_flash,whisper_turbo,whisper_turbo_t4")
dbutils.widgets.text("levels", "1,2,4,8,16,32,64")
dbutils.widgets.text("requests_per_level", "4")  # requests = max(32, level * this); defaults send 576 per method
dbutils.widgets.text("ai_transcribe_multipliers", "1,5")
FQ = f"{dbutils.widgets.get('catalog')}.{dbutils.widgets.get('schema')}"
REF = dbutils.widgets.get("reference_table")
VOL = f"/Volumes/{dbutils.widgets.get('catalog')}/{dbutils.widgets.get('schema')}/{dbutils.widgets.get('volume')}"
METHODS = [m for m in dbutils.widgets.get("methods").split(",") if m]
LEVELS = [int(x) for x in dbutils.widgets.get("levels").split(",")]
PER_LEVEL = int(dbutils.widgets.get("requests_per_level"))
AIT_MULT = [int(x) for x in dbutils.widgets.get("ai_transcribe_multipliers").split(",") if x]

ENDPOINTS = {
    "gemini_flash": "databricks-gemini-3-8-flash", "gemini_flash_lite": "databricks-gemini-3-1-flash-lite",
    "whisper_turbo": "stt-whisper-large-v3-turbo", "whisper_turbo_t4": "stt-whisper-large-v3-turbo-t4",
    "whisper_v3_tuned": "stt-whisper-large-v3-tuned", "distil_small_cpu": "stt-distil-small-cpu",
}

# COMMAND ----------

import base64, time, datetime as dt, itertools, concurrent.futures as cf
import pandas as pd
from databricks.sdk import WorkspaceClient
from databricks.sdk.config import Config

# retry_timeout_seconds keeps the SDK from silently retrying 429s; we want to see them.
w = WorkspaceClient(config=Config(http_timeout_seconds=300, retry_timeout_seconds=1))
clips = spark.table(f"{FQ}.{REF}").where("form = 'short'").orderBy("id").toPandas()
B64 = {r.id: base64.b64encode(open(r.path, "rb").read()).decode() for r in clips.itertuples()}
DUR = dict(zip(clips.id, clips.duration_s))

def body_for(method, clip_id):
    if method.startswith("gemini"):
        return {"messages": [{"role": "user", "content": [
            {"type": "text", "text": "Transcribe this audio verbatim in English. Output only the transcript."},
            {"type": "file", "file": {"file_data": f"data:audio/flac;base64,{B64[clip_id]}", "filename": f"{clip_id}.flac"}}]}]}
    return {"inputs": [B64[clip_id]]}

def one(method, clip_id):
    t0 = time.perf_counter()
    try:
        w.api_client.do("POST", f"/serving-endpoints/{ENDPOINTS[method]}/invocations", body=body_for(method, clip_id))
        return {"ok": True, "latency_s": time.perf_counter() - t0, "err": None, "audio_s": DUR[clip_id]}
    except Exception as e:
        msg = str(e)
        kind = ("429" if "429" in msg or "RESOURCE_EXHAUSTED" in msg or "rate limit" in msg.lower()
                else "SAFETY" if "SAFETY" in msg else "timeout" if "timed out" in msg.lower() else "other")
        return {"ok": False, "latency_s": time.perf_counter() - t0, "err": kind, "audio_s": DUR[clip_id], "msg": msg[:200]}

# COMMAND ----------

rows, cycle = [], itertools.cycle(clips.id.tolist())
for method in METHODS:
    one(method, clips.id.iloc[0])  # warm-up
    for level in LEVELS:
        ids = [next(cycle) for _ in range(max(32, level * PER_LEVEL))]
        t0 = time.perf_counter()
        with cf.ThreadPoolExecutor(level) as ex:
            res = list(ex.map(lambda i: one(method, i), ids))
        wall = time.perf_counter() - t0
        ok = [r for r in res if r["ok"]]
        lat = pd.Series([r["latency_s"] for r in ok])
        errs = pd.Series([r["err"] for r in res if not r["ok"]]).value_counts().to_dict()
        rows.append({"method": method, "concurrency": level, "requests": len(res), "ok": len(ok),
                     "error_pct": round(100 * (len(res) - len(ok)) / len(res), 1), "errors": str(errs),
                     "req_per_s": round(len(ok) / wall, 2), "rtfx": round(sum(r["audio_s"] for r in ok) / wall, 1),
                     "p50_s": round(lat.median(), 2) if len(lat) else None,
                     "p95_s": round(lat.quantile(0.95), 2) if len(lat) else None,
                     "sample_error": next((r.get("msg") for r in res if not r["ok"]), None)})
        print(rows[-1])
        time.sleep(5)  # let rate-limit windows recover between levels

# COMMAND ----------

# ai_transcribe: scale the batch, not the concurrency (Databricks parallelizes it for you)
for mult in AIT_MULT:
    t0 = time.perf_counter()
    spark.sql(f"""
      CREATE OR REPLACE TABLE {FQ}._ait_scale AS
      SELECT r.id, k, ai_transcribe(f.content) AS result
      FROM {FQ}.{REF} r
      JOIN read_files('{VOL}/short/', format => 'binaryFile', recursiveFileLookup => true) f
        ON f.path = concat('dbfs:', r.path)
      CROSS JOIN (SELECT explode(sequence(1, {mult})) AS k)
      WHERE r.form = 'short'""")
    wall = time.perf_counter() - t0
    n, errs = spark.sql(f"SELECT count(*), count_if(result:error_message::string IS NOT NULL) FROM {FQ}._ait_scale").first()
    audio = clips.duration_s.sum() * mult
    rows.append({"method": "ai_transcribe", "concurrency": None, "requests": n, "ok": n - errs,
                 "error_pct": round(100 * errs / n, 1), "errors": "{}", "req_per_s": round(n / wall, 2),
                 "rtfx": round(audio / wall, 1), "p50_s": None, "p95_s": None, "sample_error": None})
    print(rows[-1])

# COMMAND ----------

out = pd.DataFrame(rows)
out["run_ts"] = dt.datetime.utcnow()
out["concurrency"] = out.concurrency.astype("float64")
spark.createDataFrame(out).write.mode("append").option("mergeSchema", "true").saveAsTable(f"{FQ}.concurrency")
display(out)
