# Speech-to-text on Databricks: benchmark findings

A comparison of three ways to transcribe audio on Databricks: `ai_transcribe()`, Gemini through Unity AI Gateway,
and Whisper on Model Serving. It covers accuracy (WER), speed, and cost per audio hour.

| File | Contents |
|---|---|
| [01-setup.md](01-setup.md) | Workspace, Unity Catalog objects, how to get each option working (code), pricing inputs |
| [02-experiments.md](02-experiments.md) | Dataset, method, metrics, deviations, caveats |
| [03-results.md](03-results.md) | WER, throughput, latency, cost, and behavioural findings |
| [04-conclusions.md](04-conclusions.md) | Which option to use when, plus advantages and trade-offs |
| [05-break-even.md](05-break-even.md) | Audio hours per day to break even: provisioned Whisper vs pay-per-token Gemini (charts) |
| [06-scalability.md](06-scalability.md) | Concurrency sweep: throughput, latency, and throttling per option (charts) |

Reproduce: run the notebooks in [`../notebooks`](../notebooks) in order (`00` → `01` → `02` → `03`).
