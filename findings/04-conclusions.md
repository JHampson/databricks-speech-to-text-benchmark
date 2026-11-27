# 04 · Conclusions

These conclusions are based on the completed runs in [03](03-results.md). The runs that weren't completed (the CPU model, long files for large-v3 as shipped, `ai_transcribe` cost, and multi-replica scale-out) are listed there and aren't used here.

## The short version

**All three approaches are accurate enough for most English workloads.** On short clean clips, every option was under 2% WER on the files it transcribed. That's effectively a tie.
The choice comes down to operating model, volume, and what you need beyond plain text.

| If you need… | Start with | Why |
|---|---|---|
| Transcripts in a table, from SQL, this afternoon | **`ai_transcribe`** | No endpoint and no code. It returns timestamps and speaker diarization, it's 134× real time on batch, and processing stays inside the Databricks security perimeter. |
| Lowest latency per request, or an extra task in the same call (summarize, redact, classify) | **Gemini 3.1 Flash-Lite** via Unity AI Gateway | 0.8 s p50 on short clips and 504× real time on batch. It's about $0.08 per audio hour, pay-per-use, and a prompt can do more than transcribe. |
| An LLM with strong clean-speech accuracy, and refusals aren't a problem for you | **Gemini 3.8 Flash** | Lowest clean WER on transcribed files (1.1–1.2%), within noise of Whisper large-v3 (1.4%). But it blocked 3–7.5% of short clips for safety (8–15% WER if a refusal counts as a miss), and the promo price doubles in January. |
| Lowest unit cost at high, steady volume, full control, or no external model provider | **Whisper large-v3-turbo** on Model Serving | About $0.02 per audio hour on long files when kept busy ($0.06 on short clips). On the harder `test-other` slice, Whisper beat Gemini by about 0.75–1.5 points: large-v3 led at 3.6% and turbo scored 3.9%, against Gemini's 4.7–5.0% (3.8 Flash's rerun and Flash-Lite). `ai_transcribe` (4.1%) is within noise of turbo. The weights live in Unity Catalog, and you can fine-tune or pin versions. |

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
* **−** Safety filters can refuse legitimate audio, and not consistently. 3.8 Flash blocked 3% of short clips in one run and 7.5% in the next.
* **−** Output is free text. It can paraphrase, skip, or add words, and timestamps or diarization depend on prompting and aren't guaranteed.
* **−** Prices and model versions move. 3.8 Flash's rate doubles after December 31, 2026.
* **−** Base64 audio inline means large files are large requests.

### Whisper on Model Serving
* **+** A purpose-built ASR model gives deterministic, verbatim output with no content moderation.
* **+** Lowest marginal cost at volume. One replica is a fixed-capacity queue (about 3.3 short clips/s on an A10G), so you add replicas to scale. Linear scale-out is expected but wasn't measured here.
* **+** Full control: choose the model size, fine-tune on your domain, pin versions in Unity Catalog, and keep the weights in your account.
* **−** You own the packaging. `system.ai.whisper_large_v3` as shipped is slower than real time on long audio.
  Re-packaging the same weights (fp16, batched chunks) made it about 22× faster. Switching to turbo added about 4× more, for about 90× in total.
* **−** Fixed cost: a GPU endpoint bills whether or not it's busy. An always-on A10G (~$1,020/month) only beats Flash-Lite once it's about 25% busy on long files, or **65–70% busy on short clips** (see [05](05-break-even.md)).
* **−** Chunked long-form decoding dropped words even with the default 5 s chunk overlap. Validate long files, and consider sequential decoding or VAD segmentation.
* **−** No built-in diarization.

## Answers to the questions this set out to test
1. **Model or packaging?** Mostly packaging. Re-packaging large-v3 made it about 22× faster on the same clip, and turbo added about 4×.
2. **T4 or A10G?** About the same cost per audio hour ($0.02 long, $0.05–0.06 short). The T4 has half the fixed cost and about half the throughput. It's the better default unless you need the A10G's latency.
3. **CPU?** No. `distil-small.en` on CPU Small ran at 0.1–1.8× real time, about $0.16+ per audio hour, which is 3–8× turbo on a GPU. The run was stopped (see [03](03-results.md#stopped-or-not-run)).
4. **`ai_transcribe` cost?** No separate `AI_FUNCTIONS` charge appeared in billing during Beta, only the serverless compute running the SQL. There's no published unit price yet.
