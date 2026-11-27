# Speech-to-text on Databricks: a benchmark

This repo compares three ways to transcribe audio on Databricks on accuracy (WER), speed, concurrency, and cost per audio hour:

| Option | What it is |
|---|---|
| `ai_transcribe()` | SQL AI Function (Beta). No endpoint to manage, and it returns timestamps and speaker labels. |
| Gemini via Unity AI Gateway | Gemini 3.8 Flash and 3.1 Flash-Lite through Foundation Model APIs. Audio goes in as a `file` content part. |
| Whisper on Model Serving | `system.ai.whisper_large_v3`, re-packaged large-v3, and `whisper-large-v3-turbo` on GPU (A10G, T4), plus `distil-small.en` on CPU |

- **Write-up:** [`article/linkedin-article.md`](article/linkedin-article.md)
- **Detailed findings:** [`findings/`](findings/README.md)

## Repo layout

```
notebooks/   Databricks notebooks (source format). Run them in order.
  00_prepare_data.py               Download LibriSpeech test-clean/test-other, build short and long slices, write to a UC volume
  01_register_whisper_turbo.py     Register a Hugging Face Whisper checkpoint with MLflow (fp16, batched 30 s chunking)
  01b_register_whisper_cpu_pyfunc.py  CPU-serving wrapper (CPU containers have no ffmpeg, so it decodes with soundfile)
  02_benchmark.py                  Run every option over the same audio: WER, latency, throughput, tokens
  03_results_and_cost.py           Corpus WER, RTFx, and cost per audio hour (list price plus system.billing.usage)
  04_concurrency_sweep.py          Throughput and latency at 1–64 concurrent requests, and ai_transcribe batch scaling
scripts/     Small CLI helpers (SQL statement runner, job-run waiter)
findings/    Setup, method, results, break-even and scalability analysis, plus charts
article/     LinkedIn article draft
```

## Running it

1. **Prerequisites:**
   - A workspace with Unity Catalog and serverless notebooks.
   - The **AI Transcribe** preview enabled, for `ai_transcribe`.
   - Access to the `databricks-gemini-*` Foundation Model API endpoints.
   - GPU Model Serving.
2. Create a schema and volume, for example `main.stt_benchmark` and `main.stt_benchmark.audio`. Every notebook takes `catalog` and `schema` widgets.
3. Run `00` to load the audio.
4. Run `01` to register the Whisper variants:
   - turbo: `hf_model=openai/whisper-large-v3-turbo`
   - re-packaged large-v3: `hf_model=openai/whisper-large-v3`, `batch_size=4` (16 runs out of memory on an A10G)
5. Run `01b` for the CPU model.
6. Create the serving endpoints. `system.ai.whisper_large_v3` can be deployed directly. The endpoint names are widgets in `02`/`04` and default to `stt-*`.
7. Run `02`, then `03` and `04`.

> **GPU endpoints bill per hour while they're running.** Use scale-to-zero, and delete the endpoints when you're done.

## Dataset

[LibriSpeech ASR corpus](https://www.openslr.org/12) by Vassil Panayotov, Guoguo Chen, Daniel Povey, and Sanjeev Khudanpur,
licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The notebooks download it from OpenSLR, and no audio is redistributed here.

## Caveats

These are results on clean, read English speech, at list prices on AWS us-east-1, as of November 27, 2026. Prices, promotions, and models change.
Measure on a labeled sample of your own audio before you choose.
