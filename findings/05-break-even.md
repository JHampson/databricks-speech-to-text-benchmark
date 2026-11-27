# 05 · Break-even: provisioned Whisper vs pay-per-token Gemini

**Question:** how many hours of audio per day do you need before a dedicated Whisper endpoint is cheaper than paying per token?

## Inputs (measured November 27, 2026, AWS us-east-1 list price)

| | Cost model | Long files (8.4 min) | Short clips (~7 s) |
|---|---|---|---|
| Gemini 3.1 Flash-Lite | pay per token, ~25 audio tokens/s | **$0.076 / audio hour** | $0.086 / audio hour |
| Gemini 3.8 Flash (promo rate) | pay per token | $0.109 / audio hour | $0.120 / audio hour |
| Gemini 3.8 Flash (after December 31, 2026) | pay per token, 2× rates | $0.217 / audio hour | $0.241 / audio hour |
| Whisper turbo · GPU_MEDIUM (1x A10G), always on | 20 DBU/hr × $0.07 × 24 h = **$33.60/day** | 75× real time, so **~1,810 audio h/day capacity** | 24× real time, so **~570 audio h/day capacity** |
| Whisper turbo · GPU_SMALL (1x T4), always on | 10.48 DBU/hr × $0.07 × 24 h = **$17.61/day** | 32×, so ~760 audio h/day | 15×, so ~360 audio h/day |
| CPU Small, always on | 4 DBU/hr × $0.07 × 24 h = **$6.72/day** | not cost-effective: 0.1–1.8× real time (see [03](03-results.md#stopped-or-not-run)) | same |

Short clips are slower on Whisper because every request pays the decoder start-up cost, and one replica processes one request at a time.

Break-even audio hours per day = endpoint cost per day ÷ Gemini cost per audio hour.
**Required utilization** = break-even ÷ capacity. That's how busy the endpoint must be to beat pay-per-token.

## Answer: audio hours per day to break even (always-on endpoint)

| Endpoint (24×7) | Workload | vs Flash-Lite | vs 3.8 Flash (promo) | vs 3.8 Flash (after promo) |
|---|---|---|---|---|
| **A10G** ($33.60/day) | long files | **~440 h/day · 24% busy** | ~310 h/day · 17% | ~155 h/day · 9% |
| **A10G** | short clips | **~390 h/day · 69% busy** | ~280 h/day · 49% | ~140 h/day · 25% |
| **T4** ($17.61/day) | long files | ~230 h/day · 30% busy | ~160 h/day · 21% | ~80 h/day · 11% |
| **T4** | short clips | ~205 h/day · **57% busy** | ~145 h/day · 41% | ~75 h/day · 20% |
| **CPU Small** ($6.72/day) | n/a | can't reach break-even: at ≤1.8× real time it tops out at ~43 audio h/day | n/a | n/a |

**The workload shape matters as much as the volume.** On long recordings, an always-on A10G beats Flash-Lite once it's about a quarter busy.
On short request-style clips, it must be **about 65–70% busy**, close to its ceiling. On short clips, the T4 needs less utilization than the A10G (57% vs 69%),
because its lower price outweighs its lower throughput.

In absolute terms, ~440 audio hours a day is about 13,000 a month. That's the same as about 18 audio streams transcribed continuously, 24 hours a day.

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
    title "Daily cost vs audio volume (always-on endpoint vs pay-per-token)"
    x-axis "Audio hours transcribed per day" [0, 50, 100, 150, 200, 250, 300, 350, 400, 450, 500]
    y-axis "USD per day" 0 --> 60
    line "Gemini 3.1 Flash-Lite" [0, 3.8, 7.6, 11.4, 15.3, 19.1, 22.9, 26.7, 30.5, 34.3, 38.1]
    line "Gemini 3.8 Flash (promo)" [0, 5.4, 10.9, 16.3, 21.7, 27.1, 32.6, 38.0, 43.4, 48.9, 54.3]
    line "Whisper turbo on A10G, 24x7" [33.6, 33.6, 33.6, 33.6, 33.6, 33.6, 33.6, 33.6, 33.6, 33.6, 33.6]
    line "Whisper turbo on T4, 24x7" [17.6, 17.6, 17.6, 17.6, 17.6, 17.6, 17.6, 17.6, 17.6, 17.6, 17.6]
```

![Break-even chart](img/break-even-0.png)

*Gemini lines use long-file token rates (short clips are about 10% higher). Where a Gemini line crosses a flat endpoint line is the break-even point.*

## If you don't run the endpoint 24×7

Most batch workloads don't need an always-on endpoint. If you start it for a nightly window, or rely on scale-to-zero,
the question becomes **how much audio you feed it per hour it's up**:

| To beat… | Feed an A10G at least… (long files, max ~75) | …or (short clips, max ~24) |
|---|---|---|
| Gemini 3.1 Flash-Lite | **18 audio hours per uptime hour** (24% busy) | **16 audio hours per uptime hour** (69% busy) |
| Gemini 3.8 Flash (promo) | 13 per uptime hour (17%) | 12 per uptime hour (49%) |
| Gemini 3.8 Flash (after promo) | 6.4 per uptime hour (9%) | 5.8 per uptime hour (25%) |

So a nightly job that pushes 500 hours of long call recordings through one A10G takes about 7 hours and costs about **$9.30**.
The same audio through Flash-Lite costs about **$38**. A trickle of 20 hours a day on an always-on endpoint costs $33.60 a day,
against **$1.50** on Flash-Lite.

```mermaid
flowchart TD
    A[How much audio per day?] --> B{"Over ~150–440 h/day,<br/>or large nightly batches?"}
    B -- "No: bursty or low volume" --> C["Pay per use:<br/>ai_transcribe or Gemini Flash-Lite"]
    B -- Yes --> D{"Can you keep a GPU busy while it's up?<br/>(over 25% for long files,<br/>over 70% for short clips)"}
    D -- Yes --> E["Whisper turbo on Model Serving<br/>(~$0.02/audio h when busy)"]
    D -- "No: spiky traffic" --> F["Pay per use, or Whisper with<br/>scale-to-zero plus a batch window"]
```

## Caveats
* Cold start: scale-to-zero GPU endpoints take minutes to wake up, so they suit batch windows, not interactive requests.
* `ai_transcribe` isn't on the chart. It has no published per-unit price (Beta), and its billing hadn't been attributed when this was written.
* Gemini 3.8 Flash promo pricing ends December 31, 2026. After that, its break-even against an A10G halves (about 155 h/day on long files, 140 on short clips).
* Whisper capacity is measured on one replica at 8 concurrent requests, on LibriSpeech.
* List prices only. Committed-use discounts change the absolute numbers but not the shape.
