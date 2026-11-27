# 06 · Scalability: how many transcriptions can run at once?

[`04_concurrency_sweep.py`](../notebooks/04_concurrency_sweep.py) sent short LibriSpeech clips (~7 s average) at
1 → 64 concurrent requests from one serverless notebook. There were **no client retries**, so throttling would show up as errors.
Each level used max(32, 4 × concurrency) requests, which is 576 per method.

## Results

| Concurrency | Flash-Lite req/s | Flash-Lite p95 | 3.8 Flash req/s | 3.8 Flash p95 | Turbo A10G req/s | Turbo A10G p95 | Turbo T4 req/s | Turbo T4 p95 |
|---|---|---|---|---|---|---|---|---|
| 1 | 1.2 | 1.1 s | 0.5 | 2.0 s | 2.9 | **0.6 s** | 1.9 | 1.0 s |
| 2 | 2.5 | 1.0 s | 1.3 | 2.2 s | 2.7 | 1.2 s | 2.1 | 1.3 s |
| 4 | 4.8 | 1.0 s | 2.4 | 2.0 s | 3.4 | 1.6 s | 1.8 | 3.6 s |
| 8 | 9.4 | 1.0 s | 2.5 | 2.0 s | 3.1 | 3.1 s | 2.0 | 4.7 s |
| 16 | 18.2 | 0.9 s | 5.8 | 2.1 s | 3.5 | 5.0 s | 2.0 | 8.8 s |
| 32 | 29.4 | 4.0 s | 11.2 | 10.1 s | 3.1 | 39 s | 2.0 | 60 s |
| 64 | **30.8** | 7.6 s | 10.6 | 20.4 s | 3.3 | 74 s | 2.0 | 122 s |
| **Errors** | **0 / 576** | | 51 / 576 (8.9%), all **SAFETY** | | **0 / 576** | | **0 / 576** | |
| **Peak audio throughput** | **~220× real time** | | ~83× | | ~25× | | ~15× | |

`ai_transcribe` (batch, no concurrency setting): **200 files → 41–45× real time (5.7–6.2 files/s); 1,000 files → 99–140× (13.6–19.2 files/s), 0 errors**, across two runs.
Databricks fans the work out, so bigger batches get more parallelism with no tuning.

```mermaid
---
config:
  xyChart:
    width: 900
    height: 500
  themeVariables:
    xyChart:
      plotColorPalette: "#2272B4, #FF3621, #919191, #00A972"
---
xychart-beta
    title "Throughput vs concurrent requests (short clips, ~7 s each)"
    x-axis "Concurrent requests" [1, 2, 4, 8, 16, 32, 64]
    y-axis "Successful requests per second" 0 --> 35
    line "Gemini 3.1 Flash-Lite" [1.17, 2.47, 4.81, 9.39, 18.2, 29.4, 30.83]
    line "Gemini 3.8 Flash" [0.51, 1.27, 2.4, 2.52, 5.76, 11.17, 10.57]
    line "Whisper turbo, 1x A10G" [2.88, 2.71, 3.44, 3.1, 3.47, 3.14, 3.3]
    line "Whisper turbo, 1x T4" [1.88, 2.06, 1.8, 2.02, 2.04, 2.04, 2.0]
```

![Throughput vs concurrency](img/throughput-vs-concurrency.png)

```mermaid
---
config:
  xyChart:
    width: 900
    height: 500
  themeVariables:
    xyChart:
      plotColorPalette: "#2272B4, #FF3621, #919191, #00A972"
---
xychart-beta
    title "p95 latency vs concurrent requests"
    x-axis "Concurrent requests" [1, 2, 4, 8, 16, 32, 64]
    y-axis "p95 latency (seconds)" 0 --> 125
    line "Gemini 3.1 Flash-Lite" [1.09, 1.01, 1.01, 0.98, 0.94, 4.02, 7.57]
    line "Gemini 3.8 Flash" [1.97, 2.24, 2.03, 1.99, 2.14, 10.14, 20.43]
    line "Whisper turbo, 1x A10G" [0.59, 1.21, 1.64, 3.08, 4.96, 39.0, 73.77]
    line "Whisper turbo, 1x T4" [0.98, 1.28, 3.58, 4.65, 8.83, 59.82, 122.13]
```

![p95 latency vs concurrency](img/latency-vs-concurrency.png)

## What it means

**A single-GPU Whisper endpoint is a queue, not a pool.** Throughput is flat from concurrency 1 to 64, at about 3.3 req/s on an A10G and about 2.0 on a T4.
The custom MLflow endpoint processes one request at a time and doesn't batch across requests, so extra concurrency just adds wait time.
Turbo on an A10G has the **lowest single-request latency of anything tested (0.31 s p50)**, but p95 passes 5 s at about 16 in-flight requests.

* **Capacity per A10G replica** is about 3.3 short clips per second, or about 25 seconds of audio per second.
  That's enough for **about 20 live audio streams** sent in near-real-time chunks, or about 570 audio hours a day of short clips. On long files, where batched chunking helps, it's about 1,800 a day (75× real time, from [03](03-results.md)).
* **To serve more, add replicas.** Workload size *Medium* or *Large*, or more provisioned concurrency, multiplies throughput and cost linearly.
  Linear scale-out is expected but **wasn't measured**. The multi-replica test is listed under [Stopped or not run](03-results.md#stopped-or-not-run).
* **Faster per replica:** cross-request batching (a custom pyfunc that micro-batches), or an optimized runtime such as faster-whisper/CTranslate2.

**Gemini scales elastically.** Flash-Lite throughput grows almost linearly to 16–32 concurrent requests and levels off at about 30 req/s (~220× real time).
That level-off is probably the single-notebook client, not the service: there were **zero 429s at 64 concurrent requests**, so this is a lower bound on capacity.
Above 16 concurrent requests, p95 rises from about 1 s to 4–8 s. For guaranteed capacity at higher volume, use Unity AI Gateway rate limits per team and consider provisioned throughput.

**3.8 Flash is slower and less predictable under load.** Its throughput is about a third of Flash-Lite's, and SAFETY blocks hit 8.9% of requests (51 of 576).
The sweep cycles the same clips, so the blocked ones repeat.

**`ai_transcribe` scales with batch size, not threads.** Going from 200 to 1,000 files raised throughput from about 43× to 99–140× real time (two runs) with zero errors. The 1,000-file batch repeats each of the 200 clips five times.
For backfills, give it the whole table in one statement instead of looping.

## Rule-of-thumb sizing

| Need | Option | Sizing |
|---|---|---|
| Interactive, under 1 s per clip, low volume | Whisper turbo · A10G | 1 replica holds p95 under 2 s up to about 4 concurrent requests |
| Interactive, bursty, unknown peak | Gemini 3.1 Flash-Lite | Tested to 64 concurrent with no 429s. p95 is about 1 s up to 16 concurrent. |
| Steady high volume, latency-tolerant | Whisper turbo, N replicas | N ≈ peak audio seconds per second ÷ 25 (A10G) or ÷ 15 (T4) |
| Large backfill from a table | `ai_transcribe` | One SQL statement. 1,000 clips took 74 s. |
