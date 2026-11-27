# Three ways to turn audio into text on Databricks, benchmarked

*Whisper on Model Serving, Gemini through Unity AI Gateway, or one SQL function: what 108 minutes of audio taught me about accuracy, speed, and cost.*

---

Every company I talk to has an audio problem. Call recordings, meeting archives, field interviews, voicemail. It's thousands of hours of the most honest data in the business, and none of it is queryable.

On Databricks, you have three good ways to change that:

1. **`ai_transcribe()`**, a SQL AI Function. No endpoint, no model, just SQL.
2. **Gemini through Unity AI Gateway**, a multimodal LLM you prompt with the audio file.
3. **Whisper on Model Serving**, a dedicated speech model on a GPU endpoint you control.

I ran the same 210 audio files through all three, plus a few variants, on one workspace in a single day.

**The short version:** they're all accurate enough on clean English speech. On short clean clips, every option was under 2% word error rate. The real decision is about **operating model**: how much audio you have, how steady it is, and what you need besides text.

---

## How I tested

- **Audio:** [LibriSpeech](https://www.openslr.org/12) (CC BY 4.0), which is read English audiobooks with human reference transcripts. The set had 100 clean clips, 100 "harder speaker" clips, and 10 recordings of about 8.5 minutes built from whole chapters. That's 108.6 minutes in total.
- **Accuracy:** word error rate (WER), the share of words the model got wrong, after Whisper's standard text normalizer so "Mr." vs "mister" doesn't count.
- **Speed:** how many seconds of audio each option transcribes per wall-clock second. "100×" means an hour of audio in 36 seconds.
- **Cost:** list price on AWS us-east-1, from `system.billing.list_prices` and the published Model Serving and Foundation Model API rates.
- **Load:** 8 parallel requests for the main runs, plus a sweep from 1 to 64.
- **Reality check:** I checked my cost math against `system.billing.usage`. The GPU hours matched exactly, and Gemini came within ±10%. The whole benchmark cost about $13 in serving.

All the notebooks are linked at the end, so you can rerun this on your own audio. You should, because LibriSpeech isn't a call centre.

---

## Option 1: `ai_transcribe()`, the one-liner

An admin enables **AI Transcribe** on the Previews page (it's in Beta). Then:

```sql
SELECT path, ai_transcribe(content) AS t
FROM read_files('/Volumes/main/stt/audio/', format => 'binaryFile');
```

You get a VARIANT back with segments, start and end timestamps, and **speaker labels**. Diarization is always on, with no extra model or prompt.

**What I measured:** 1.9% WER on clean clips, 4.1% on harder speakers, and 2.3% on the long recordings, with zero failures. It transcribed 84 minutes of long-form audio in 38 seconds (134× real time). When I gave it 1,000 clips instead of 200, throughput rose from about 45× to 99–140× real time across two runs, with no tuning, because Databricks fans the work out for you.

**Why you'd pick it:**
- Zero infrastructure, and it works anywhere SQL runs: notebooks, the SQL editor, Lakeflow Jobs, and pipelines.
- Timestamps and speaker IDs come built in.
- Processing stays inside the Databricks security perimeter, and inputs aren't stored.

**Watch out for:**
- It's Beta: English and Spanish, 1 hour and 512 MB per file, and only some regions.
- You can't swap models or add vocabulary hints.
- The per-unit price isn't published yet. In my runs, no separate `AI_FUNCTIONS` charge showed up in `system.billing.usage`. The only cost I saw was the serverless compute running the SQL. Don't plan around that: Beta pricing can change at GA.

---

## Option 2: Gemini through Unity AI Gateway

Gemini models are available as Foundation Model API endpoints, with an OpenAI-compatible interface. Send the audio as a `file` content part:

```python
b64 = base64.b64encode(open("/Volumes/main/stt/audio/call.flac", "rb").read()).decode()
resp = client.chat.completions.create(
    model="databricks-gemini-3-1-flash-lite",
    messages=[{"role": "user", "content": [
        {"type": "text", "text": "Transcribe this audio verbatim. Output only the transcript."},
        {"type": "file", "file": {"file_data": f"data:audio/flac;base64,{b64}", "filename": "call.flac"}},
    ]}],
)
```

Two gotchas: `input_audio` content parts are rejected, so use `file`. Gemini 3.8 Flash also rejects the `temperature` parameter.

**What I measured:**
- **Gemini 3.1 Flash-Lite** was the speed champion. It had **0.8 s median latency** on short clips and handled the long recordings at 504× real time. WER was 1.7% clean, 5.0% harder, and 1.3% long.
- **Gemini 3.8 Flash** had the lowest error rate on the clean clips it transcribed (1.2%). That's within noise of Whisper large-v3 (1.4%), not a clear win. On harder speakers it scored 4.7–5.8% across two runs. If you count its refusals (below) as misses, its short-clip error rate rises to 8–15%, the worst in the test.
- Audio costs about **25 input tokens per second**, so an audio hour is about 90,000 tokens. That puts Flash-Lite at about **$0.08 per audio hour**, and 3.8 Flash at about $0.11 on its current promotional rate, which doubles after December 31, 2026.

**The surprise: Gemini 3.8 Flash refused some of my audio, and not consistently.** In one run, 6 of 200 short clips came back `blocked due to: SAFETY`. In the next run, the same clips gave 15 of 200. These were public-domain novels being read aloud. Flash-Lite blocked none in either run. If you transcribe insurance claims, emergency calls, or court proceedings, plan a fallback path. And don't retry these errors: they're `400`s, and my first client wasted about 45 seconds on each one.

**Why you'd pick it:**
- Pay per token, so nothing when idle, and it scales instantly. I pushed Flash-Lite to 64 concurrent requests with **zero throttling errors**.
- It's promptable. Transcribe, translate, summarize, redact PII, or pull out structured fields in the same call.
- Unity AI Gateway adds rate limits, usage tracking, and guardrails across every model you call.

**Watch out for:**
- The output is generated text. It can paraphrase or tidy up, and timestamps and diarization depend on your prompt.
- Prices and model versions change, so pin versions and re-benchmark.

---

## Option 3: Whisper on Model Serving

This is a purpose-built speech model on a GPU you control. You have two ways in.

**The zero-registration path:** `system.ai.whisper_large_v3` is already in Unity Catalog. Deploy it to a GPU endpoint in one command.

**The faster path:** register `openai/whisper-large-v3-turbo` yourself. It isn't in `system.ai`. The trick is the inference config:

```python
asr = transformers.pipeline("automatic-speech-recognition",
                            model="openai/whisper-large-v3-turbo", torch_dtype=torch.float16)
mlflow.transformers.log_model(
    transformers_model=asr, name="model", task="automatic-speech-recognition",
    model_config={"chunk_length_s": 30, "batch_size": 16,
                  "generate_kwargs": {"language": "en", "task": "transcribe"}},
    registered_model_name="main.stt.whisper_large_v3_turbo")
```

Both endpoints take `{"inputs": ["<base64 audio>"]}` and return text.

**What I measured, and why packaging matters more than the model:**

| | WER clean / harder | Speed (short / long) | $ per audio hour |
|---|---|---|---|
| large-v3, as shipped in `system.ai` | **1.4% / 3.6%** | **0.3×** / **0.75×** (slower than real time) | $4.17 short, $1.87 long |
| large-v3, re-packaged (fp16, batched chunks) | 1.5% / 3.6% | 6.5× / 11× | $0.13 long, $0.22 short |
| **large-v3-turbo, A10G** | 1.8% / 3.9% | 24× / **75×** | **$0.02** long, $0.06 short |
| large-v3-turbo, T4 | 1.8% / 3.9% | 15× / 32× | $0.02 long, $0.05 short |

*(GPU cost assumes the endpoint is kept busy. A10G = GPU_MEDIUM at $1.40/hr. T4 = GPU_SMALL at $0.73/hr.)*

As shipped, the `system.ai` model was as accurate as any Whisper variant on short clips. All three were within 0.5 points of each other, which is inside my noise band. It was also slower than real time: **191 seconds for an 89-second clip**. On the same clip, turbo took **2.1 seconds**. fp16 plus batched chunking accounts for most of that gap, and the lighter turbo decoder accounts for the rest.

**Does it need an A10G?** No. Turbo runs fine on a T4 (GPU_SMALL). It's half the price per hour and about half the speed, so the cost per audio hour comes out about the same. Pick the T4 if you want the lower fixed bill.

**Can it run on CPU?** Not cost-effectively. A distilled `distil-small.en` on a CPU endpoint costs about 38% as much per hour as a T4, but it ran at 1.8× real time at best and about 0.1× under load. That's at least $0.16 per audio hour, 3–8× more than turbo on a GPU. I stopped the run. Also note that CPU serving containers don't include ffmpeg, so you'd need a small custom wrapper to decode audio.

**Why you'd pick it:**
- Lowest marginal cost at volume: about **$0.02 per audio hour** on a busy GPU.
- Strongest on the harder speakers: 3.6–3.9%, against 4.7–5.0% for Gemini, so ahead by about 0.75–1.5 points. `ai_transcribe` (4.1%) is within noise. Output is verbatim, with no content filter.
- Full control. You can fine-tune on your domain, pin versions in Unity Catalog, and keep the weights in your account.

**Watch out for:**
- **You own the packaging.** Batch size has to fit the GPU. Re-packaged large-v3 at `batch_size=16` ran out of memory on every long file, and I had to drop it to 4.
- **Chunking can drop words.** Turbo lost about 10% of the words in 2 of 10 long recordings at 30-second chunk boundaries, and re-packaged large-v3 lost 5–9% on several files. That happened even with the pipeline's default 5-second chunk overlap, so check long-file output. Sequential decoding or splitting on silence before you send are the next things to try.
- **One GPU is a queue, not a pool.** Throughput stayed flat at about 3.3 requests per second from 1 to 64 concurrent requests, and latency just grew. To serve more, add replicas.

---

## The question everyone asks: when does a dedicated GPU pay off?

A GPU endpoint bills by the hour whether it's busy or idle. Gemini bills by the token. An always-on A10G costs **$33.60 a day**.

![Daily cost vs audio volume](../findings/img/break-even-0.png)

**Break-even for an always-on A10G is about 440 audio hours a day against Flash-Lite**, about 310 against 3.8 Flash, and about 155 once the Flash promo ends. For a T4, roughly halve those.

**But workload shape matters as much as volume.** Those figures are for long recordings, where the A10G runs at 75× real time. On short request-style clips it manages only about 24×, so the same break-even needs it **65–70% busy**, close to its ceiling. Long files favour the GPU, and short bursty clips favour pay-per-token.

Most batch workloads don't need a 24×7 endpoint, though. Here's a better way to frame it: **for every hour the GPU is up, feed it at least 16–18 audio hours** to beat Flash-Lite. On long files it can do about 75. On short clips it can do about 24.

- A nightly job that pushes 500 hours of recordings through one A10G costs about **$9.30**. Flash-Lite costs about $38.
- A trickle of 20 hours a day costs $33.60 on an always-on GPU, and **$1.50** on Flash-Lite.

---

## How many transcriptions can run at once?

![Throughput vs concurrency](../findings/img/throughput-vs-concurrency.png)

- **Gemini Flash-Lite** scaled almost linearly to about 30 requests per second, with no throttling at 64 concurrent requests. That ceiling was probably my single test client, not the service.
- **Whisper turbo on one A10G** held about 3.3 requests per second at any concurrency. It had the **fastest single request of anything I tested (0.31 s)**, but p95 latency passed 5 seconds once about 16 requests were in flight. Each GPU replica handles about 20 live streams' worth of audio.
- **`ai_transcribe`** doesn't have a concurrency setting at all. Give it a bigger batch and it goes faster.

---

## So which should you use?

![Word error rate, harder speakers](../findings/img/summary-wer.png)

*Differences under about 0.5 points are within noise for this sample size. The meaningful gap is Whisper and `ai_transcribe` (3.6–4.1%) against Gemini (4.7–5.0%).*

- **Use `ai_transcribe` when** you want transcripts in a table this afternoon, need timestamps and speakers, and your audio is English or Spanish. It's the shortest path from a volume of files to a queryable table.
- **Use Gemini 3.1 Flash-Lite when** traffic is bursty or low to moderate (under a few hundred audio hours a day), you want sub-second responses, or you want to summarize, classify, or redact in the same call.
- **Use Whisper large-v3-turbo on Model Serving when** volume is high and steady, difficult speakers are common (Whisper beat Gemini there by about 0.75–1.5 points), you can't have a model refuse content, or you need to fine-tune and keep the weights in your account. Start on a T4.
- **Skip** the as-shipped `system.ai` large-v3 for anything beyond short clips. Re-package it, or use turbo.

![Cost per audio hour](../findings/img/summary-cost.png)

---

## Caveats, because benchmarks lie

- LibriSpeech is clean, read speech. Noisy, conversational, or 8 kHz telephone audio will raise every option's error rate, and not equally.
- With about 1,900 words per short slice, differences under about 0.5 points are noise.
- These are list prices from November 27, 2026. Promotions end and models change.
- **My own harness had bugs, and I reran around them.** I wrote FLAC files straight to a Unity Catalog volume, which left their headers broken (lesson: write audio to local disk, then copy it). And my first client retried SAFETY refusals, which slowed Gemini 3.8 Flash. Both are fixed, and the numbers above come from the reruns. One thing I couldn't test was scaling a Whisper endpoint out to multiple GPUs. Linear scaling is expected but not measured.

**Run it on your own audio.** Take 100 of your recordings, have someone transcribe them by hand, and point the notebooks at them. An afternoon of measurement beats a quarter of guessing.

---

*The notebooks for data prep, model registration, the benchmark, cost analysis, and the concurrency sweep: [github.com/JHampson/databricks-speech-to-text-benchmark](https://github.com/JHampson/databricks-speech-to-text-benchmark)*

*What are you transcribing, and which of these would you reach for first? I'm curious where your break-even lands.*

#Databricks #SpeechToText #GenAI #Whisper #Gemini #DataEngineering #MLOps
