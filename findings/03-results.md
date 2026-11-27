# 03 · Key results

> **Status (November 27, 2026):** All GPU and API options are complete. distil-small on CPU and large-v3 as shipped on long files are blocked
> by the FLAC header bug (see 02). Their rows say *pending* or *blocked*.
> `ai_transcribe` cost is waiting on `system.billing.usage`, which lags by a few hours.

## Accuracy: WER % (lower is better)

| Option | short · test-clean | short · test-other | long · test-clean (8.4 min files) | Failed requests |
|---|---|---|---|---|
| `ai_transcribe` | 1.92 | 4.07 | 2.26 | 0 / 210 |
| Gemini 3.8 Flash | **1.18** | 5.83 | **1.12** | **6 / 210 (SAFETY block)** |
| Gemini 3.1 Flash-Lite | 1.65 | 5.01 | 1.34 | 0 / 210 |
| Whisper large-v3-turbo · A10G | 1.79 | **3.90** | 3.91 (see note) | 0 / 210 |
| Whisper large-v3 (system.ai, as shipped) · A10G | **1.37** | **3.55** | *blocked: FLAC header bug, see 02* | 2 / 200 short (same bug) |
| Whisper large-v3 (tuned) · A10G | **1.51** | **3.62** | 3.80 (batch 4; deletions on several files) | 0 / 210 at batch 4 (batch 16: 10/10 long OOM) |
| Whisper large-v3-turbo · T4 | 1.79 | 3.90 | 4.14 (same 2 files drop text) | 0 / 210 |
| distil-small.en · CPU | *pending* | *pending* | *pending* | |

**Turbo long-form note:** 8 of 10 files scored 0.7–2.8% WER. Two files (7729-102255 and 8230-279154) each lost about 130 words,
scoring 13.5% and 11.4%. These are deletions at 30 s chunk boundaries from the chunked pipeline.
Without those two, turbo's long-form WER is about 1.9%. The fixes are overlap (`stride_length_s`), sequential long-form decoding,
or VAD-based segmentation before sending.

## Speed

RTFx = seconds of audio per wall-clock second, for the whole batch, with 8 client threads (`ai_transcribe`: one SQL statement).

| Option | Short: 200 files, 24.3 min | Long: 10 files, 84.3 min | p50 / p95 latency (short) | p50 / p95 latency (8.4 min file) |
|---|---|---|---|---|
| `ai_transcribe` | 32 s · **45×** | 38 s · **134×** | n/a (batch) | n/a (batch) |
| Gemini 3.8 Flash | 115 s · 13× | 26 s · 194× | 1.8 s / 9.0 s | 12.3 s / 20.5 s |
| Gemini 3.1 Flash-Lite | 21 s · **69×** | 10 s · **504×** | **0.8 s / 1.1 s** | **5.3 s / 6.4 s** |
| Whisper turbo · 1x A10G | 62 s · 24× | 67 s · 75× | 2.4 s / 3.5 s | 37 s / 54 s |
| Whisper large-v3 as shipped · 1x A10G | 4,337 s · **0.3×** | spot check: 89 s clip in **191 s (0.5×)** | 175 s / 192 s (queued) | |
| Whisper large-v3 tuned · 1x A10G | 226 s · 6.5× | 461 s · 11× (batch 4) | 8.9 s / 14.1 s | 261 s p50 |
| Whisper turbo · 1x T4 | 98 s · 15× | 159 s · 32× | 3.8 s / 5.5 s | 90 s / 128 s |
| distil-small.en · CPU Small | *pending* | *pending* | | |

On the same 89 s spot-check clip, turbo took **2.1 s** and as-shipped large-v3 took 191 s, about 90× slower.
**Tuned large-v3** (same weights, fp16 plus batched chunking) took **8.5 s** on that clip, so packaging explains about 22× of the gap and the turbo model the remaining ~4×.
But it returned 171 of ~226 words. The chunked pipeline dropped text at boundaries, which is the same failure mode turbo showed on 2 long files. The full run will quantify it.

Gemini 3.8 Flash's short-clip wall time (115 s) is inflated by the six SAFETY-blocked requests, which take about 45 s each to fail, and a handful of retried 429s.

## Cost per audio hour (list price, AWS us-east-1)

| Option | Short clips | Long files | Basis |
|---|---|---|---|
| Gemini 3.8 Flash | $0.12 | $0.11 | ~25 audio tokens/s + ~190 output tokens/min. **Promo rate. About $0.22–0.24 after December 31, 2026.** |
| Gemini 3.1 Flash-Lite | $0.09 | **$0.08** | Same token profile, cheaper rates |
| Whisper turbo · A10G | $0.06 | **$0.02** | $1.40/hr ÷ RTFx, **endpoint kept 100% busy** |
| `ai_transcribe` | *pending billing* | *pending billing* | `system.billing.usage`, `AI_FUNCTIONS` |
| Whisper turbo · T4 | $0.05 | **$0.02** | $0.73/hr ÷ RTFx. Half the price per hour, about half the speed, so similar cost per audio hour. |
| Whisper large-v3 as shipped · A10G | **$4.17** | n/a | $1.40/hr ÷ 0.34 RTFx. The most accurate Whisper here, and the most expensive option by 20× or more. |
| Whisper large-v3 tuned · A10G | $0.22 | $0.13 | $1.40/hr ÷ RTFx. 32 decoder layers vs turbo's 4 make short clips decoder-bound. |
| distil-small.en · CPU | *pending* | *pending* | $0.28/hr ÷ RTFx |

A dedicated endpoint only reaches those per-hour numbers when it's busy. An A10G left up 24×7 costs about **$1,000 a month**
whether it transcribes one hour or 1,000 hours. Gemini and `ai_transcribe` bill only for what you send.
At $0.08–0.12 per audio hour, Gemini costs the same as an always-on A10G at about **8,500–12,800 audio hours a month**,
and below that Gemini is cheaper. At 75× real time, one A10G can process about 55,000 audio hours a month if it's kept fully busy.
Scale-to-zero narrows the gap, at the price of a multi-minute cold start.

## Behaviour worth knowing

| Finding | Detail |
|---|---|
| **Gemini 3.8 Flash refuses some audio** | 6 of 210 LibriSpeech clips (public-domain fiction) failed with `BAD_REQUEST … blocked due to: SAFETY`. Flash-Lite blocked none. If your audio includes violence, medical, or legal content (claims, 911, court), plan a fallback path. |
| **Gemini token accounting** | `prompt_tokens` was a steady ~25 per audio second. `usage.audio_input_tokens` was under-reported (~4.9k vs ~12.6k) on 4 of 10 long files, so use `prompt_tokens` for cost. |
| **Gemini 3.8 Flash API quirks** | It rejects `temperature`, and it rejects `input_audio` content parts. Use `file` with a data URI. |
| **`ai_transcribe` gives you more than text** | Segment timestamps and speaker labels come back for free, with no extra prompt or model. |
| **`system.ai.whisper_large_v3` is not tuned for throughput** | It decodes sequentially, uses no batching, and runs a single sync worker. It's fine for short clips, but long audio is slower than real time on an A10G. |
| **Chunked Whisper can drop text** | 2 of 10 long files lost about 10% of their words at chunk boundaries. It's deterministic: the same two files fail identically on A10G and T4. |
| **Batch size must fit the GPU** | Tuned large-v3 with `batch_size=16` hit **CUDA out of memory** on every 8-minute file under 8 concurrent requests (24 GB A10G). Turbo's smaller decoder fits at 16. Large-v3 is being rerun at `batch_size=4`. |
| **CPU containers have no ffmpeg** | The stock transformers ASR pipeline can't decode audio bytes on CPU serving. Wrap it in a pyfunc that decodes with `soundfile` ([`01b`](../notebooks/01b_register_whisper_cpu_pyfunc.py)). |
