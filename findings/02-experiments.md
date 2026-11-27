# 02 · Experiments

## Dataset

[LibriSpeech](https://www.openslr.org/12) (CC BY 4.0): read English audiobooks with human reference transcripts.
It's clean, labeled, and public, so anyone can reproduce the numbers. It is **not** call-centre audio.
See the caveats below. ([`00_prepare_data.py`](../notebooks/00_prepare_data.py))

| Slice | Files | Audio | Avg length | Purpose |
|---|---|---|---|---|
| `short / test-clean` | 100 random utterances | 13.3 min | 8.0 s (max 30 s) | Clean speech, request-style workloads |
| `short / test-other` | 100 random utterances | 11.0 min | 6.6 s (max 31 s) | Harder speakers and accents |
| `long / test-clean` | 10 whole chapters, utterances concatenated with 0.3 s gaps | 84.3 min | 8.4 min | Batch transcription of recordings |
| **Total** | **210** | **108.6 min** | | |

## Method

For each option and slice, [`02_benchmark.py`](../notebooks/02_benchmark.py):

1. Sends **one warm-up request**, which isn't recorded, so scale-from-zero and cold caches don't count against anyone.
2. Sends every file with **8 concurrent client threads**, using a serverless notebook in the same region.
   Retries with exponential backoff, up to six attempts. **In the runs reported here, the client retried every error, including SAFETY `400`s.** That inflated Gemini 3.8 Flash's short-clip wall time (see [03](03-results.md#speed)). The notebook now retries only 429, 5xx, and timeouts.
3. Records per-file latency, the batch wall time, and Gemini token usage.
4. `ai_transcribe` runs as one `CREATE TABLE AS SELECT … ai_transcribe(content) FROM read_files(…)`.
   Databricks parallelizes it, so only batch wall time is recorded.

### Metrics

* **WER (word error rate)**: corpus-level, meaning total errors ÷ total reference words, after Whisper's `EnglishTextNormalizer`
  on both sides. That way "Mr." vs "mister", casing, and punctuation aren't counted as errors. Failed requests are excluded from WER and reported separately.
* **RTFx (inverse real-time factor)**: seconds of audio transcribed per wall-clock second for the whole batch. 100× means one hour of audio in 36 seconds.
* **Cost per audio hour**:
  * Token-billed (Gemini): measured tokens × list price.
  * Instance-billed (Model Serving): $/hr ÷ measured RTFx. **This assumes the endpoint is kept busy.** Idle time is billed too, see the conclusions.
  * `ai_transcribe`: DBUs attributed in `system.billing.usage`.

## Deviations from the original plan

* **Large-v3 as shipped was too slow to benchmark on long files.** On one A10G, `system.ai.whisper_large_v3` took **191 s for an 89 s clip**,
  which is slower than real time. It decodes long audio sequentially, and the endpoint runs a single sync worker.
  The full long-form slice would have needed about 3 GPU-hours. So:
  * `whisper_v3` runs the long slice on **2 files only**, with **client-side chunking** into 30 s pieces cut at the quietest point, sent in parallel.
  * `whisper_v3_tuned` was added. It's the **same large-v3 weights** packaged like turbo (fp16, batched 30 s chunking),
    which separates "model" from "packaging".
* **GPU_SMALL (T4) and CPU variants were added** to answer "do I really need an A10G?"

## Caveats

* 100 utterances (about 1,900 words) per short slice means differences under about 0.5 WER points are within noise.
* LibriSpeech is read speech. Conversational, noisy, multi-speaker, or telephony (8 kHz) audio will raise every option's WER,
  probably by different amounts. Run [`02_benchmark.py`](../notebooks/02_benchmark.py) on your own labeled sample before you decide.
* Latency was measured from a serverless notebook in the same region, with one replica per custom endpoint.
  More replicas scale Model Serving throughput linearly, at a linear cost.
* Gemini model behaviour and promotional prices change over time. The numbers are from November 27, 2026.

## Data bug found during the run: FLAC headers written to a UC volume

`00_prepare_data.py` wrote FLAC files with `soundfile` **directly to `/Volumes/...`**. The volume's FUSE mount doesn't support the
seek-back that libsndfile uses to finalize the header, so every file has `total_samples = 0` in its STREAMINFO block.

* **Unaffected:** decoders that stream the audio: ffmpeg (GPU Whisper containers), Gemini, and `ai_transcribe`.
* **Broken:** anything that trusts the header. `soundfile.read` fails with `array is too big`, which hit
  (a) the CPU pyfunc endpoint and (b) the client-side chunking used for system.ai large-v3 on files over 30 s.
* **Fix:** write audio to local disk (`/tmp`), then copy it to the volume. Validate with `soundfile.info(path).frames > 0`.
* **Status:** [`00_prepare_data.py`](../notebooks/00_prepare_data.py) now applies this fix and asserts on the frame count. The original runs used audio written **before** the fix. The affected runs (large-v3 as shipped on long files, plus the Gemini 3.8 Flash and `ai_transcribe` reruns) were redone on a corrected copy (`audio_v2` / `reference_v2`, same clips). No other numbers depend on the header.
