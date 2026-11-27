# 05 · Break-even: provisioned Whisper vs pay-per-token Gemini

**Question:** how many hours of audio per day do you need before a dedicated Whisper endpoint is cheaper than paying per token?

## Inputs (measured November 27, 2026, AWS us-east-1 list price)

| | Cost model | Cost |
|---|---|---|
| Gemini 3.1 Flash-Lite | pay per token: 25 audio tokens/s, ~178 output tokens/min | **$0.076 / audio hour** |
| Gemini 3.8 Flash (promo rate) | pay per token | **$0.109 / audio hour** |
| Gemini 3.8 Flash (after December 31, 2026) | pay per token, 2× rates | **$0.217 / audio hour** |
| Whisper turbo · GPU_MEDIUM (1x A10G), always on | 20 DBU/hr × $0.07 × 24 h | **$33.60 / day** |
| Whisper turbo · GPU_SMALL (1x T4), always on | 10.48 DBU/hr × $0.07 × 24 h | **$17.61 / day** (throughput still being measured) |
| CPU Small, always on | 4 DBU/hr × $0.07 × 24 h | **$6.72 / day** (throughput still being measured) |

Break-even audio hours per day = endpoint cost per day ÷ Gemini cost per audio hour.

## Answer: audio hours per day to break even (always-on endpoint)

| Endpoint (24×7) | vs Flash-Lite | vs 3.8 Flash (promo) | vs 3.8 Flash (after promo) | Endpoint capacity |
|---|---|---|---|---|
| **A10G** ($33.60/day) | **~440 h/day** | ~310 h/day | ~155 h/day | ~1,800 h/day (75× real time) |
| **T4** ($17.61/day) | ~230 h/day | ~160 h/day | ~80 h/day | *pending* |
| **CPU Small** ($6.72/day) | ~90 h/day | ~60 h/day | ~30 h/day | *pending* (may not keep up) |

Put another way, an always-on A10G only beats Flash-Lite once it's **about 25% utilized** (440 of 1,800 possible audio hours a day).
That's roughly 13,000 audio hours a month, or about 18 agents in a contact centre transcribing every minute of every 24-hour day.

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

*Where a Gemini line crosses a flat endpoint line is the break-even point.*

## If you don't run the endpoint 24×7

Most batch workloads don't need an always-on endpoint. If you start it for a nightly window, or rely on scale-to-zero,
the question becomes **how much audio you feed it per hour it's up**:

| To beat… | Feed an A10G at least | (it can do ~75) |
|---|---|---|
| Gemini 3.1 Flash-Lite | **18 audio hours per uptime hour** | 25% busy |
| Gemini 3.8 Flash (promo) | 13 audio hours per uptime hour | 17% busy |
| Gemini 3.8 Flash (after promo) | 6.4 audio hours per uptime hour | 9% busy |

So a nightly job that pushes 500 hours of call recordings through one A10G takes about 7 hours and costs about **$9.30**.
The same audio through Flash-Lite costs about **$38**. A trickle of 20 hours a day on an always-on endpoint costs $33.60 a day,
against **$1.50** on Flash-Lite.

```mermaid
flowchart TD
    A[How much audio per day?] --> B{"Over ~150–440 h/day,<br/>or large nightly batches?"}
    B -- "No: bursty or low volume" --> C["Pay per use:<br/>ai_transcribe or Gemini Flash-Lite"]
    B -- Yes --> D{"Can you keep a GPU<br/>over 25% busy while it's up?"}
    D -- Yes --> E["Whisper turbo on Model Serving<br/>(~$0.02/audio h when busy)"]
    D -- "No: spiky traffic" --> F["Pay per use, or Whisper with<br/>scale-to-zero plus a batch window"]
```

## Caveats
* Cold start: scale-to-zero GPU endpoints take minutes to wake up, so they suit batch windows, not interactive requests.
* `ai_transcribe` isn't on the chart yet. Its per-unit price isn't published and the billing data is still landing.
* Gemini 3.8 Flash promo pricing ends December 31, 2026. After that, its break-even against an A10G halves to about 155 h/day.
* List prices only. Committed-use discounts change the absolute numbers but not the shape.
