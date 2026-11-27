# Databricks notebook source
# MAGIC %md
# MAGIC # 03 · Results, throughput, and cost per audio hour
# MAGIC * **Accuracy**: corpus-level WER after Whisper's English text normalizer.
# MAGIC * **Throughput**: RTFx = seconds of audio processed per wall-clock second, at the concurrency used in 02.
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
# keep the latest run of each method/form
latest = runs.sort_values("start_utc").groupby(["method", "form"]).tail(1)
p = p.merge(latest[["method", "form"]], on=["method", "form"]).sort_values("run_ts").groupby(["method", "id"]).tail(1)

acc = []
for (m, f, s), g in p.groupby(["method", "form", "subset"]):
    ok = g[g.ok]
    acc.append({"method": m, "form": f, "subset": s, "n": len(g), "failed": int((~g.ok).sum()),
                "wer_pct": round(100 * jiwer.wer(list(ok.ref_norm), list(ok.hyp_norm)), 2),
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
    audio_hr = r.audio_s / 3600
    rtfx = r.audio_s / r.wall_s
    row = {"method": r.method, "form": r.form, "audio_min": round(r.audio_s / 60, 1), "wall_s": round(r.wall_s, 1),
           "rtfx": round(rtfx, 1), "concurrency": r.concurrency}
    if r.method in GPU:
        gpu, usd_hr = GPU[r.method]
        row["usd_per_audio_hr"] = round(usd_hr / rtfx, 4)           # 1 GPU fully utilised at measured throughput
        row["basis"] = f"1x {gpu} @ ${usd_hr:.2f}/hr ÷ RTFx"
    elif r.method.startswith("gemini"):
        row["usd_per_audio_hr"] = round(token_cost(r.method, g) / audio_hr, 4)
        row["prompt_tokens_per_s"] = round(g.prompt_tokens.sum() / g.duration_s.sum(), 1)
        row["out_tokens_per_audio_min"] = round(g.completion_tokens.sum() / (g.duration_s.sum() / 60), 1)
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
