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
scripts/     CLI helpers: SQL statement runner, job-run waiter, results exporter
results/     Raw benchmark outputs as CSV
findings/    Setup, method, results, break-even and scalability analysis, plus charts
article/     LinkedIn article draft
```

## Running it

**Prerequisites:**
- A workspace with Unity Catalog and serverless notebooks.
- The **AI Transcribe** preview enabled, for `ai_transcribe`.
- Access to the `databricks-gemini-*` Foundation Model API endpoints.
- GPU Model Serving.

Every notebook takes `catalog`, `schema`, and (where it reads audio) `volume` widgets. The defaults are `main` / `stt_benchmark` / `audio`.

**1. Create the schema and volume**

```sql
CREATE SCHEMA IF NOT EXISTS main.stt_benchmark;
CREATE VOLUME IF NOT EXISTS main.stt_benchmark.audio;
```

**2. Load the audio:** run `00_prepare_data`.

**3. Register the models.** Leave `model_name` blank, and it's derived from `catalog.schema` and the Hugging Face model name:

| Notebook | Widgets | Registers |
|---|---|---|
| `01_register_whisper_turbo` | `hf_model=openai/whisper-large-v3-turbo` | `main.stt_benchmark.whisper_large_v3_turbo` |
| `01_register_whisper_turbo` | `hf_model=openai/whisper-large-v3`, `batch_size=4` (16 runs out of memory on an A10G) | `main.stt_benchmark.whisper_large_v3` |
| `01b_register_whisper_cpu_pyfunc` | defaults (`distil-whisper/distil-small.en`) | `main.stt_benchmark.distil_small_en_cpu` |

**4. Create the serving endpoints.** These names are the defaults the benchmark notebooks expect. Repeat for each row, changing `name`, `entity_name`, `entity_version`, and `workload_type`:

```bash
databricks serving-endpoints create --json '{
  "name": "stt-whisper-large-v3-turbo",
  "config": {"served_entities": [{
    "entity_name": "main.stt_benchmark.whisper_large_v3_turbo", "entity_version": "1",
    "workload_type": "GPU_MEDIUM", "workload_size": "Small", "scale_to_zero_enabled": true}]}}'
```

| Endpoint name | `entity_name` | `workload_type` |
|---|---|---|
| `stt-whisper-large-v3` | `system.ai.whisper_large_v3` (version 3) | `GPU_MEDIUM` |
| `stt-whisper-large-v3-tuned` | `main.stt_benchmark.whisper_large_v3` | `GPU_MEDIUM` |
| `stt-whisper-large-v3-turbo` | `main.stt_benchmark.whisper_large_v3_turbo` | `GPU_MEDIUM` |
| `stt-whisper-large-v3-turbo-t4` | `main.stt_benchmark.whisper_large_v3_turbo` | `GPU_SMALL` |
| `stt-distil-small-cpu` | `main.stt_benchmark.distil_small_en_cpu` | `CPU` |

**5. Run the benchmark:** run `02_benchmark` (pick methods with the `methods` widget), then `03_results_and_cost` and `04_concurrency_sweep`.

**6. Export the results (optional):**

```bash
DATABRICKS_CONFIG_PROFILE=<profile> DATABRICKS_WAREHOUSE_ID=<warehouse-id> \
  python scripts/export_results.py --fq main.stt_benchmark --out results/
```

> **GPU endpoints bill per hour while they're running.** Use scale-to-zero, and delete the endpoints when you're done.

## Results data

[`results/`](results) holds the raw outputs behind the findings: `predictions.csv` (one row per file per method, with hypothesis, WER, latency, and tokens),
`runs.csv` (batch wall times), `concurrency.csv` (the sweep), and `reference.csv` (LibriSpeech reference transcripts).
File paths and raw error messages were removed, and `error_kind` keeps the failure category.

## Dataset

[LibriSpeech ASR corpus](https://www.openslr.org/12) by Vassil Panayotov, Guoguo Chen, Daniel Povey, and Sanjeev Khudanpur,
licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The notebooks download it from OpenSLR. No audio is redistributed here. `results/reference.csv` contains the LibriSpeech reference transcripts under the same license.

## Caveats

These are results on clean, read English speech, at list prices on AWS us-east-1, as of November 27, 2026. Prices, promotions, and models change.
Measure on a labeled sample of your own audio before you choose.
