# 04 · Conclusions (preliminary)

> These are based on the completed runs (`ai_transcribe`, Gemini Flash and Flash-Lite, and Whisper turbo on A10G).
> They'll be revised when the large-v3, T4, and CPU runs land.

## The short version

**All three approaches are accurate enough for most English workloads.** On clean speech, every option was under 2% WER on short clips.
The choice comes down to operating model, volume, and what you need beyond plain text.

| If you need… | Start with | Why |
|---|---|---|
| Transcripts in a table, from SQL, this afternoon | **`ai_transcribe`** | No endpoint and no code. It returns timestamps and speaker diarization, it's 134× real time on batch, and processing stays inside the Databricks security perimeter. |
| Lowest latency per request, or an extra task in the same call (summarize, redact, classify) | **Gemini 3.1 Flash-Lite** via Unity AI Gateway | 0.8 s p50 on short clips and 504× real time on batch. It's about $0.08 per audio hour, pay-per-use, and a prompt can do more than transcribe. |
| Best clean-speech accuracy from an LLM | **Gemini 3.8 Flash** | Lowest clean WER (1.1–1.2%), but it blocked 3% of files for safety and the promo price doubles in January. |
| Lowest unit cost at high, steady volume, full control, or no external model provider | **Whisper large-v3-turbo** on Model Serving | About $0.02 per audio hour when kept busy. It was best on the harder `test-other` slice (3.9%). The weights live in Unity Catalog, and you can fine-tune or pin versions. |

## Advantages and trade-offs

### `ai_transcribe`
* **+** Zero infrastructure: one SQL function that works in notebooks, the SQL editor, Lakeflow Jobs, and pipelines.
* **+** Structured output: segments, timestamps, and speaker IDs (always-on diarization).
* **+** It scales on its own. 84 minutes of audio took 38 s with no tuning.
* **+** Governance: runs inside the Databricks security perimeter, and inputs aren't stored.
* **−** Beta. Admins must enable it, it's English and Spanish only, it's limited to 1 hour and 512 MB per file, and only some regions have it.
* **−** No knobs: no model choice, vocabulary hints, or prompt. Per-unit price isn't published yet.
* **−** Batch-oriented, so it isn't a low-latency request/response API.

### Gemini through Unity AI Gateway
* **+** Fastest per request in this test (Flash-Lite) and pay-per-token, so you pay nothing when idle.
* **+** Promptable: transcribe, translate, summarize, extract fields, or redact PII in one call, and it supports many languages.
* **+** Unity AI Gateway adds rate limits, usage tracking, inference tables, and guardrails across every model you call.
* **−** Safety filters can refuse legitimate audio (6/210 on 3.8 Flash).
* **−** Output is free text. It can paraphrase, skip, or add words, and timestamps or diarization depend on prompting and aren't guaranteed.
* **−** Prices and model versions move. 3.8 Flash's rate doubles after December 31, 2026.
* **−** Base64 audio inline means large files are large requests.

### Whisper on Model Serving
* **+** A purpose-built ASR model gives deterministic, verbatim output with no content moderation.
* **+** Lowest marginal cost at volume, and throughput scales linearly with replicas.
* **+** Full control: choose the model size, fine-tune on your domain, pin versions in Unity Catalog, and keep the weights in your account.
* **−** You own the packaging. `system.ai.whisper_large_v3` as shipped is slower than real time on long audio.
  fp16 plus batched chunking (or turbo) makes it about 90× faster.
* **−** Fixed cost: a GPU endpoint bills whether or not it's busy. An always-on A10G (~$1,020/month) breaks even with Gemini at about 8,500–12,800 audio hours a month.
* **−** Chunk boundaries can drop words on long audio unless you add overlap or VAD segmentation.
* **−** No built-in diarization.

## Open questions (pending runs)
1. How much of large-v3's slowness is model and how much is packaging? (`whisper_v3_tuned`)
2. Is a T4 (GPU_SMALL, $0.73/hr) cheaper per audio hour than an A10G?
3. Is a CPU endpoint with `distil-small.en` viable for low-volume, latency-tolerant work?
4. What does `ai_transcribe` actually cost per audio hour? (`system.billing.usage`)
