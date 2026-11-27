# 01 · Setup

Everything here was run on a Databricks workspace on AWS us-east-1 (Enterprise tier) on November 27, 2026.
The notebooks are in [`../notebooks`](../notebooks) and run as serverless notebook jobs (environment version 4).

## Unity Catalog objects

| Object | Name |
|---|---|
| Schema | `main.stt_benchmark` |
| Volume (audio) | `/Volumes/main/stt_benchmark/audio/{short,long}/` |
| Reference transcripts | `main.stt_benchmark.reference` |
| Results | `…predictions` (one row per file per method), `…runs` (one row per batch, with wall time) |
| Registered models | `…whisper_large_v3_turbo`, `…whisper_large_v3_tuned`, `…distil_whisper_small_en` |

## The options under test

| Key | What it is | Where it runs | Billing |
|---|---|---|---|
| `ai_transcribe` | `ai_transcribe()` SQL AI Function (Beta) | Databricks-managed, called from SQL or `spark.sql` | AI Functions, usage-based |
| `gemini_flash` | Gemini 3.8 Flash, audio passed as a `file` content part | Foundation Model APIs through Unity AI Gateway (`databricks-gemini-3-8-flash`) | Pay per token |
| `gemini_flash_lite` | Gemini 3.1 Flash-Lite | Foundation Model APIs through Unity AI Gateway (`databricks-gemini-3-1-flash-lite`) | Pay per token |
| `whisper_v3` | `system.ai.whisper_large_v3` v3, deployed as shipped | Model Serving, GPU_MEDIUM (1x A10G) | Per GPU-hour (20 DBU/hr) |
| `whisper_v3_tuned` | Same large-v3 weights, re-packaged with fp16 + batched 30 s chunking | Model Serving, GPU_MEDIUM (1x A10G) | Per GPU-hour (20 DBU/hr) |
| `whisper_turbo` | `openai/whisper-large-v3-turbo`, fp16 + batched 30 s chunking | Model Serving, GPU_MEDIUM (1x A10G) | Per GPU-hour (20 DBU/hr) |
| `whisper_turbo_t4` | Same turbo model | Model Serving, GPU_SMALL (1x T4) | Per GPU-hour (10.48 DBU/hr) |
| `distil_small_cpu` | `distil-whisper/distil-small.en` (166M), fp32 + chunking | Model Serving, CPU Small (4 concurrency) | Per concurrency-hour (4 DBU/hr). **Stopped: not cost-effective**, see [03](03-results.md#stopped-or-not-run). |

All Model Serving endpoints use workload size **Small**, with scale-to-zero enabled.

## Getting each option working

### 1. `ai_transcribe` (zero setup)

A workspace admin enables **AI Transcribe** on the **Previews** page. After that it's one SQL call:

```sql
SELECT path, ai_transcribe(content) AS t
FROM read_files('/Volumes/main/stt/audio/', format => 'binaryFile');
```

The output is a VARIANT that holds `response.segments[]` (`start`, `end`, `speaker_id`, `text`) and `response.duration_seconds`.
Speaker diarization is always on. Limits: one hour and 512 MB per file, and English and Spanish only.

To flatten it to plain text:

```sql
array_join(transform(cast(t:response.segments AS ARRAY<VARIANT>), s -> s:text::string), ' ')
```

### 2. Gemini through Unity AI Gateway

The endpoint is OpenAI-compatible. Send the audio as a base64 data URI in a **`file`** content part.
`input_audio` is rejected, and so is `temperature` on Gemini 3.8 Flash.

```python
from databricks.sdk import WorkspaceClient
import base64

w = WorkspaceClient()
client = w.serving_endpoints.get_open_ai_client()
b64 = base64.b64encode(open("/Volumes/main/stt/audio/call.flac", "rb").read()).decode()

resp = client.chat.completions.create(
    model="databricks-gemini-3-8-flash",
    messages=[{"role": "user", "content": [
        {"type": "text", "text": "Transcribe this audio verbatim. Output only the transcript."},
        {"type": "file", "file": {"file_data": f"data:audio/flac;base64,{b64}", "filename": "call.flac"}},
    ]}],
)
```

Gemini returns `content` as a list of parts (`[{"type": "text", "text": …}]`), so join the text parts.
Audio costs about **25 input tokens per second** (90,000 tokens per audio hour).

### 3. Whisper on Model Serving

**Option A: `system.ai.whisper_large_v3` (no registration).** Deploy it straight from the catalog:

```bash
databricks serving-endpoints create --json '{
  "name": "whisper-large-v3",
  "config": {"served_entities": [{"entity_name": "system.ai.whisper_large_v3", "entity_version": "3",
             "workload_type": "GPU_MEDIUM", "workload_size": "Small", "scale_to_zero_enabled": true}]}}'
```

**Option B: register large-v3-turbo yourself.** `system.ai` doesn't ship the turbo variant. Package it with the MLflow transformers flavor
([`01_register_whisper_turbo.py`](../notebooks/01_register_whisper_turbo.py)). The inference config does the heavy lifting:

```python
asr = transformers.pipeline("automatic-speech-recognition", model="openai/whisper-large-v3-turbo",
                            torch_dtype=torch.float16)
mlflow.transformers.log_model(
    transformers_model=asr, name="model", task="automatic-speech-recognition",
    model_config={"chunk_length_s": 30, "batch_size": 16,
                  "generate_kwargs": {"language": "en", "task": "transcribe"}},
    registered_model_name="main.stt.whisper_large_v3_turbo")
```

Both options take the same request, a base64 audio file in `inputs`, and return `{"predictions": ["…text…"]}`:

```python
w.api_client.do("POST", "/serving-endpoints/whisper-large-v3-turbo/invocations",
                body={"inputs": [base64.b64encode(audio_bytes).decode()]})
```

Gotchas:
* English-only checkpoints (`*.en`, such as `distil-small.en`) reject the `language`/`task` generate arguments, so drop them for those models.
* The default CLI or SDK HTTP timeout (60 s) is too short for long files on slow configurations. Raise `http_timeout_seconds`.
* CPU endpoints need fp32 (no fp16) and a smaller `batch_size`.

## Pricing inputs (AWS us-east-1 list, November 2026)

| Item | Rate | Source |
|---|---|---|
| $/DBU, Serverless Real-Time Inference and Gemini serving | $0.07 | `system.billing.list_prices` |
| GPU_MEDIUM (1x A10G) | 20 DBU/hr = **$1.40/hr** | Model Serving pricing page |
| GPU_SMALL (1x T4) | 10.48 DBU/hr = **$0.73/hr** | Model Serving pricing page |
| CPU Small (4 concurrency) | 4 DBU/hr = **$0.28/hr** | Observed in `system.billing.usage` (1 DBU/hr per provisioned concurrency unit) |
| Gemini 3.8 Flash | 10.714 DBU/M input, 53.571 DBU/M output ($0.75 / $3.75 per M) | Proprietary FM serving pricing. **This is a promotional rate until December 31, 2026, and doubles afterward.** |
| Gemini 3.1 Flash-Lite | 8.929 DBU/M audio input, 26.786 DBU/M output ($0.63 / $1.88 per M) | Proprietary FM serving pricing |
| `ai_transcribe` | Not published (Beta). Billed under `AI_FUNCTIONS`. | Taken from `system.billing.usage` after the run |
