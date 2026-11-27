# Databricks notebook source
# MAGIC %md
# MAGIC # 03 · Results, throughput, and cost per audio hour
# MAGIC * **Accuracy**: corpus-level WER after Whisper's English text normalizer, reported two ways: over transcribed files only, and over all files with failures scored as 100% wrong.
# MAGIC * **Throughput**: RTFx = seconds of audio *successfully transcribed* per wall-clock second, at the concurrency used in 02.
# MAGIC * **Cost**:
# MAGIC   * Whisper on GPU serving is billed per instance-hour, whether busy or idle. Cost per audio hour = $/hr ÷ sustained RTFx.
# MAGIC   * Gemini is billed per token, so cost = tokens × list price.
# MAGIC   * `ai_transcribe` is billed under AI Functions; actual DBUs come from `system.billing.usage`, which lags by a few hours.

# COMMAND ----------

# MAGIC %pip install jiwer --quiet
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "main")
dbutils.widgets.text("schema", "stt_benchmark")
dbutils.widgets.text("usd_per_dbu", "0.07")          # AWS us-east list price, Serverless Real-Time Inference / Gemini serving
FQ = f"{dbutils.widgets.get('catalog')}.{dbutils.widgets.get('schema')}"
USD_PER_DBU = float(dbutils.widgets.get("usd_per_dbu"))
# Model Serving list rates: GPU_SMALL = 1x T4 (10.48 DBU/hr), GPU_MEDIUM = 1x A10G (20 DBU/hr)
GPU = {"whisper_v3": ("A10G", 20.0 * USD_PER_DBU), "whisper_v3_tuned": ("A10G", 20.0 * USD_PER_DBU),
       "whisper_turbo": ("A10G", 20.0 * USD_PER_DBU), "whisper_turbo_t4": ("T4", 10.48 * USD_PER_DBU),
       "distil_small_cpu": ("CPU Small (4 concurrency)", 4.0 * USD_PER_DBU)}  # CPU = 1 DBU/hr per concurrency unit

# DBU per 1M tokens (Databricks proprietary FM serving price list, Nov 2026). Audio input billed at the audio rate where listed.
TOKEN_DBU = {
    "gemini_flash":      {"audio_in": 10.714, "text_in": 10.714, "out": 53.571},  # Gemini 3.8 Flash (promo rate until 2026-12-31)
    "gemini_flash_lite": {"audio_in": 8.929,  "text_in": 4.464,  "out": 26.786},  # Gemini 3.1 Flash-Lite
}

# COMMAND ----------

import jiwer, pandas as pd

p = spark.table(f"{FQ}.predictions").toPandas()
runs = spark.table(f"{FQ}.runs").toPandas()
# Keep the latest run of each method/form, and only the predictions written by that same run (match on run_ts),
# so a partial rerun can never mix with an older run's predictions.
latest = runs.sort_values("start_utc").groupby(["method", "form"]).tail(1)
p = p.merge(latest[["method", "form", "run_ts"]], on=["method", "form", "run_ts"])

def corpus_wer(g, failures_as_errors):
    """Corpus WER. failures_as_errors=True scores each failed or blocked file as 100% wrong (all reference words deleted)."""
    ok = g[g.ok]
    errors = sum(jiwer.process_words(r, h).wer * len(r.split()) for r, h in zip(ok.ref_norm, ok.hyp_norm))
    words = ok.ref_norm.str.split().str.len().sum()
    if failures_as_errors:
        failed_words = g[~g.ok].ref_norm.str.split().str.len().sum()
        errors, words = errors + failed_words, words + failed_words
    return round(100 * errors / words, 2) if words else None

acc = []
for (m, f, s), g in p.groupby(["method", "form", "subset"]):
    ok = g[g.ok]
    acc.append({"method": m, "form": f, "subset": s, "n": len(g), "failed": int((~g.ok).sum()),
                "wer_pct_transcribed": corpus_wer(g, False),     # failures excluded
                "wer_pct_all_files": corpus_wer(g, True),        # failures scored as 100% wrong
                "p50_latency_s": round(ok.latency_s.median(), 2) if ok.latency_s.notna().any() else None,
                "p95_latency_s": round(ok.latency_s.quantile(0.95), 2) if ok.latency_s.notna().any() else None})
acc = pd.DataFrame(acc)
display(acc)

# COMMAND ----------

def token_cost(method, g):
    r = TOKEN_DBU[method]
    # usage.audio_input_tokens is sometimes under-reported on long files, while prompt_tokens stays at ~25 tokens/s of audio.
    # Bill all prompt tokens at the audio rate (the text prompt is only ~24 tokens), which is the conservative choice.
    dbu = (g.prompt_tokens.sum() * r["audio_in"] + g.completion_tokens.sum() * r["out"]) / 1e6
    return dbu * USD_PER_DBU

cost = []
for _, r in latest.iterrows():
    g = p[(p.method == r.method) & (p.form == r.form)]
    # Count only audio that was actually transcribed. Failed or blocked files consume wall time but deliver nothing.
    ok_audio_s = g[g.ok].duration_s.sum()
    audio_hr = ok_audio_s / 3600
    rtfx = ok_audio_s / r.wall_s
    row = {"method": r.method, "form": r.form, "audio_min": round(r.audio_s / 60, 1),
           "transcribed_min": round(ok_audio_s / 60, 1), "wall_s": round(r.wall_s, 1),
           "rtfx_transcribed": round(rtfx, 1), "concurrency": r.concurrency}
    if ok_audio_s == 0:
        row["basis"] = "no successful transcriptions"; cost.append(row); continue
    if r.method in GPU:
        gpu, usd_hr = GPU[r.method]
        row["usd_per_audio_hr"] = round(usd_hr / rtfx, 4)           # 1 GPU fully utilised at measured throughput
        row["basis"] = f"1x {gpu} @ ${usd_hr:.2f}/hr ÷ RTFx"
    elif r.method.startswith("gemini"):
        row["usd_per_audio_hr"] = round(token_cost(r.method, g) / audio_hr, 4)
        row["prompt_tokens_per_s"] = round(g.prompt_tokens.sum() / ok_audio_s, 1)
        row["out_tokens_per_audio_min"] = round(g.completion_tokens.sum() / (ok_audio_s / 60), 1)
        row["basis"] = "tokens × list price"
    else:
        row["basis"] = "system.billing.usage (below)"
    cost.append(row)
cost = pd.DataFrame(cost)
display(cost)

# COMMAND ----------

# MAGIC %md ### Actual billed DBUs (validates the list-price math; usage lands with a delay)

# COMMAND ----------

windows = " OR ".join(
    f"(usage_start_time < '{r.end_utc + pd.Timedelta(minutes=5)}' AND usage_end_time > '{r.start_utc - pd.Timedelta(minutes=5)}')"
    for _, r in latest.iterrows())
display(spark.sql(f"""
  SELECT billing_origin_product, sku_name, usage_metadata.endpoint_name, date_trunc('HOUR', usage_start_time) hour,
         round(sum(usage_quantity), 4) dbus
  FROM system.billing.usage
  WHERE usage_date >= current_date() - 3
    AND identity_metadata.run_as = current_user()
    AND billing_origin_product IN ('AI_FUNCTIONS', 'MODEL_SERVING', 'AI_GATEWAY')
    AND ({windows})
  GROUP BY ALL ORDER BY hour, 1"""))
