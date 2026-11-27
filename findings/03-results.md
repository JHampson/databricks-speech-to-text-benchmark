# 03 · Key results

All numbers come from runs on November 27, 2026. The raw data is in [`../results/`](../results) (`predictions.csv`, `runs.csv`, `concurrency.csv`).
Runs that were stopped or not run are listed under [Stopped or not run](#stopped-or-not-run) at the end, not mixed into the tables.

## Accuracy: WER % (lower is better)

WER is shown two ways. **Transcribed** scores only the files that came back. **All files** scores each failed or blocked file as 100% wrong.
They differ only where requests failed.

| Option | short · test-clean | short · test-other | long · test-clean (8.4 min files) | Failed |
|---|---|---|---|---|
| `ai_transcribe` | 1.92 | 4.07 | 2.26 | 0 / 210 |
| Gemini 3.8 Flash ¶ | 1.17 (all files: **14.61**) | 4.65 (all files: **9.75**) | 1.12 | **15 / 200 short (7.5%), SAFETY blocks**. 0 / 10 long. |
| Gemini 3.1 Flash-Lite | 1.65 | 5.01 | 1.34 | 0 / 210 |
| Whisper large-v3 (system.ai, as shipped) · A10G | 1.37 † | **3.55** † | 1.57 (2 files only §) | 2 / 200 short † |
| Whisper large-v3 (re-packaged, batch 4) · A10G | 1.51 | 3.62 | 3.80 | 0 / 210 |
| Whisper large-v3-turbo · A10G | 1.79 | 3.90 | 3.91 | 0 / 210 |
| Whisper large-v3-turbo · T4 | 1.79 | 3.90 | 4.14 | 0 / 210 |

† The two as-shipped large-v3 failures are a bug in **my benchmark harness**, not the model. The client-side chunking for clips of 30 s or more
couldn't decode the bad FLAC headers (see [02](02-experiments.md)). Scored as 100% wrong, they give 4.21 / 7.69. That measures the harness, not Whisper.

¶ The figures are from the **rerun** with the fixed retry policy. The first run blocked only 6 / 200 short clips and scored 1.18 / 5.83 (all files: 7.88 / 8.25).
**3.8 Flash's refusals aren't deterministic.** The same clips were blocked at 3% in one run and 7.5% in the next, and its harder-speaker WER moved by more than a point between runs.

§ Long-file runs for as-shipped large-v3 used 2 files (1188-133604, 2094-142345) with client-side 30 s chunks cut at silence, because a full run would take about 3.5 GPU-hours. On the same two files, every other option scored 1.1–2.7%, so 1.57% is in line with the field.

**How to read the gaps.** About 1,900 reference words per short slice means differences under about 0.5 points are within noise.
* **Clean speech:** everything from 1.2% to 1.9% is effectively tied when you only score transcribed files.
* **Harder speakers:** the two large-v3 variants (3.55–3.62) lead. Turbo (3.90) and `ai_transcribe` (4.07) are within noise of them.
  Gemini is behind: Flash-Lite at 5.0, and 3.8 Flash at 4.7 in the rerun (5.8 in the first run). That's about 0.75–1.5 points behind Whisper.
* **Gemini 3.8 Flash's blocked files** are a real product behaviour. If a refused file counts as a miss, its short-clip WER is the worst in the test (8–15% depending on the run).

**Long-form note.** Turbo's 3.91% comes from two files (7729-102255 and 8230-279154), which each lost about 130 words and scored 13.5% and 11.4%.
The other 8 files scored 0.7–2.8%. The failure is deterministic: the same two files fail identically on A10G and T4.
Re-packaged large-v3 spread its deletions more widely, losing 5–9% of the words on several files.
The pipeline already overlaps chunks (`stride_length_s` defaults to `chunk_length_s / 6`, which is 5 s), so missing overlap isn't the cause.
Candidate fixes are sequential long-form decoding (no `chunk_length_s`) or VAD-based segmentation before sending. Neither was tested here.

## Speed

RTFx = seconds of audio **successfully transcribed** per wall-clock second for the whole batch, with 8 client threads (`ai_transcribe`: one SQL statement).

| Option | Short: 200 files, 24.3 min | Long: 10 files, 84.3 min | p50 / p95 latency, short (successful) | p50 / p95 latency, 8.4 min file |
|---|---|---|---|---|
| `ai_transcribe` | 32 s · **45×** | 38 s · **134×** | n/a (batch) | n/a (batch) |
| Gemini 3.8 Flash | 86 s · 15× ‡ | 26 s · 194× | 1.8 s / 3.4 s | 12.3 s / 20.5 s |
| Gemini 3.1 Flash-Lite | 21 s · **69×** | 10 s · **504×** | **0.8 s / 1.1 s** | **5.3 s / 6.4 s** |
| Whisper large-v3 as shipped · 1x A10G | 4,337 s · **0.3×** | 2 files: 1,345 s · **0.75×** § | 175 s / 192 s (queued) | ~21 min per file |
| Whisper large-v3 re-packaged · 1x A10G | 226 s · 6.5× | 461 s · 11× | 8.9 s / 14.1 s | 261 s p50 |
| Whisper turbo · 1x A10G | 62 s · 24× | 67 s · 75× | 2.4 s / 3.5 s | 37 s / 54 s |
| Whisper turbo · 1x T4 | 98 s · 15× | 159 s · 32× | 3.8 s / 5.5 s | 90 s / 128 s |

‡ From the rerun with the fixed retry policy, which retries only 429, 5xx, and timeouts. Blocked requests now fail in under 3 s.
The first run retried every error, including SAFETY `400`s. Each blocked request held a thread for about 45 s, which showed up as 115 s and 12×, with a p95 of 4.3 s.
The no-retry concurrency sweep ([06](06-scalability.md)) agrees with the rerun: about 14× at 8 concurrent requests.

**Packaging vs model, on the same 89 s clip:**

| Configuration | Time | Speed-up vs as shipped |
|---|---|---|
| large-v3 as shipped (fp32, sequential long-form, no batching) | 191 s | 1× |
| large-v3 re-packaged (fp16, 30 s chunks, batched) | 8.5 s | **~22×, from packaging alone** |
| large-v3-turbo, same packaging | 2.1 s | **a further ~4×, from the smaller turbo decoder** (~90× in total) |

## Cost per audio hour (list price, AWS us-east-1)

The cost here is per hour of audio **successfully transcribed**.

| Option | Short clips | Long files | Basis |
|---|---|---|---|
| Gemini 3.1 Flash-Lite | $0.09 | **$0.08** | ~25 audio tokens/s + ~190 output tokens/min at list rates |
| Gemini 3.8 Flash | $0.12 | $0.11 | Same token profile. **Promo rate. About $0.22–0.24 after December 31, 2026.** |
| Whisper turbo · A10G | $0.06 | **$0.02** | $1.40/hr ÷ RTFx, **endpoint kept 100% busy** |
| Whisper turbo · T4 | $0.05 | **$0.02** | $0.73/hr ÷ RTFx. Half the price per hour and about half the speed, so a similar cost per audio hour. |
| Whisper large-v3 re-packaged · A10G | $0.22 | $0.13 | $1.40/hr ÷ RTFx. 32 decoder layers (vs turbo's 4) make short clips decoder-bound. |
| Whisper large-v3 as shipped · A10G | **$4.17** | $1.87 | $1.40/hr ÷ 0.34 RTFx. Tied for the most accurate, and at least 20× the cost of any other option. |
| `ai_transcribe` | no separate charge observed | no separate charge observed | Beta, with no published unit price. **No `AI_FUNCTIONS` usage appeared in `system.billing.usage`** for any of three `ai_transcribe` runs, even though billing data was current to more than 2 hours after the last run. The only cost seen was the serverless compute running the SQL. Expect this to change at GA. |

A dedicated endpoint only reaches those per-hour numbers when it's busy. An A10G left up 24×7 costs about **$1,000 a month**
whether it transcribes one hour or 1,000 hours. Gemini and `ai_transcribe` bill only for what you send.
See [05](05-break-even.md) for the break-even points. They differ a lot between long files and short clips.

## Does list-price math match the bill?

`system.billing.usage` landed for the day's runs, so I checked the estimates against it:

| Item | Estimate | Billed | Difference |
|---|---|---|---|
| A10G GPU endpoint, one full hour | 20 DBU | **20.000 DBU** | exact |
| Gemini 3.8 Flash, whole day (token math at list rates) | 7.60 DBU | 8.30 DBU | billed **+9%** |
| Gemini 3.1 Flash-Lite, whole day | 5.49 DBU | 4.91 DBU | billed **−11%** (consistent with the published Flash-Lite promotion) |

* **Gemini:** list-price token math is good to about ±10%.
* **Endpoint config updates bill briefly for two instances:** the hours where I swapped a model version showed 21.4 DBU on an A10G and 5.2 DBU on a 4 DBU/hr CPU endpoint, because old and new served together.
* **Total serving spend for the whole benchmark** (all GPU, CPU, and Gemini endpoints, including idle and warm-up time) was about **154 DBU, roughly $11 at list price**.

## Behaviour worth knowing

| Finding | Detail |
|---|---|
| **Gemini 3.8 Flash refuses some audio, and not consistently** | 6 of 200 short LibriSpeech clips (public-domain fiction) were blocked with `BAD_REQUEST … blocked due to: SAFETY` in one run, and 15 of 200 in the next. Flash-Lite blocked none in either run. If your audio includes violence, medical, or legal content (claims, 911, court), plan a fallback path. |
| **Gemini token accounting** | `prompt_tokens` was a steady ~25 per audio second. `usage.audio_input_tokens` was under-reported (~4.9k vs ~12.6k) on 4 of 10 long files, so use `prompt_tokens` for cost. |
| **Gemini 3.8 Flash API quirks** | It rejects `temperature`, and it rejects `input_audio` content parts. Use `file` with a data URI. |
| **`ai_transcribe` returns more than text** | Segment timestamps and speaker labels come back with no extra prompt or model. |
| **`system.ai.whisper_large_v3` isn't tuned for throughput** | It decodes sequentially, uses no batching, and runs a single sync worker. It's fine for short clips, but long audio is slower than real time on an A10G. |
| **Chunked Whisper can drop text** | Turbo dropped about 10% of the words in 2 of 10 long files, deterministically. Re-packaged large-v3 dropped 5–9% on several. Chunk overlap was already on. |
| **Batch size must fit the GPU** | Re-packaged large-v3 with `batch_size=16` hit **CUDA out of memory** on every 8-minute file under 8 concurrent requests (24 GB A10G). `batch_size=4` fixed it. Turbo fits at 16. |
| **CPU containers have no ffmpeg** | The stock transformers ASR pipeline can't decode audio bytes on CPU serving. Wrap it in a pyfunc that decodes with `soundfile` ([`01b`](../notebooks/01b_register_whisper_cpu_pyfunc.py)). |
| **Retry policy matters** | Retrying client errors (4xx) turns a fast refusal into a ~45 s stall per request and skews throughput. Retry only 429, 5xx, and timeouts. |

## Stopped or not run

| Run | Outcome |
|---|---|
| **distil-small.en on CPU Small** | **Stopped: not cost-effective.** CPU Small costs about 38% as much per hour as a T4 ($0.28 vs $0.73), so it needs at least about 5.7× real time on short clips to match the T4's cost per audio hour. The best it managed was **1.8×** (an 89 s WAV spot check). Under the benchmark's load (8 concurrent requests on a 4-concurrency endpoint) it fell to about **0.1×**, handling about 44 short clips in an hour. At best that's about **$0.16 per audio hour, 3–8× the cost of turbo on a GPU**, and far slower. On the spot check it also produced about 12% more words than the reference, which suggests repetition. The run was cancelled. |
| **Multi-replica Whisper scale-out** | Not run. Scaling the endpoint to workload size Medium needs a manual approval step. Linear scale-out is expected but not measured. |
