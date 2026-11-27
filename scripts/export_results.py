"""Export benchmark result tables to CSV for publishing.

Usage:
    DATABRICKS_CONFIG_PROFILE=<profile> DATABRICKS_WAREHOUSE_ID=<id> \
        python scripts/export_results.py --fq main.stt_benchmark --out results/

Drops workspace-specific columns (file paths, raw error text) and keeps a coarse error_kind instead.
"""
import argparse, csv, os, sys
from databricks.sdk import WorkspaceClient
from databricks.sdk.service.sql import Disposition, Format, StatementState

ERROR_KIND = """CASE WHEN ok THEN NULL
     WHEN error ILIKE '%SAFETY%' THEN 'safety_block'
     WHEN error ILIKE '%out of memory%' THEN 'cuda_oom'
     WHEN error ILIKE '%array is too big%' THEN 'flac_header_decode'
     WHEN error ILIKE '%ffmpeg%' THEN 'no_ffmpeg'
     WHEN error ILIKE '%timed out%' THEN 'timeout'
     WHEN error ILIKE '%429%' OR error ILIKE '%RESOURCE_EXHAUSTED%' THEN 'throttled'
     ELSE 'other' END"""

QUERIES = {
    "reference": "SELECT id, form, subset, round(duration_s, 3) AS duration_s, reference FROM {fq}.reference ORDER BY form, subset, id",
    "predictions": f"""SELECT run_ts, method, form, subset, id, round(duration_s, 3) AS duration_s, ok, {ERROR_KIND} AS error_kind,
                              round(latency_s, 3) AS latency_s, retries, prompt_tokens, completion_tokens, audio_tokens,
                              round(wer, 5) AS wer, hypothesis
                       FROM {{fq}}.predictions ORDER BY run_ts, method, form, id""",
    "runs": """SELECT run_ts, method, form, n, concurrency, round(wall_s, 2) AS wall_s, round(audio_s, 2) AS audio_s,
                      start_utc, end_utc FROM {fq}.runs ORDER BY start_utc""",
    # Latest sweep per method only: earlier sweeps can be superseded (e.g. a fixed error-count check).
    "concurrency": """SELECT run_ts, method, concurrency, requests, ok, error_pct, errors, req_per_s, rtfx, p50_s, p95_s
                      FROM {fq}.concurrency
                      QUALIFY run_ts = max(run_ts) OVER (PARTITION BY method)
                      ORDER BY method, concurrency, requests""",
}


def fetch(w, wh, sql):
    r = w.statement_execution.execute_statement(warehouse_id=wh, statement=sql, wait_timeout="50s",
                                                disposition=Disposition.INLINE, format=Format.JSON_ARRAY)
    while r.status.state in (StatementState.PENDING, StatementState.RUNNING):
        r = w.statement_execution.get_statement(r.statement_id)
    if r.status.state != StatementState.SUCCEEDED:
        sys.exit(f"query failed: {r.status.error.message if r.status.error else r.status.state}")
    cols = [c.name for c in r.manifest.schema.columns]
    rows, chunk = list(r.result.data_array or []), r.result
    while chunk.next_chunk_index is not None:
        chunk = w.statement_execution.get_statement_result_chunk_n(r.statement_id, chunk.next_chunk_index)
        rows += chunk.data_array or []
    return cols, rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fq", required=True, help="catalog.schema holding the benchmark tables")
    ap.add_argument("--out", default="results")
    a = ap.parse_args()
    w = WorkspaceClient()  # auth from DATABRICKS_CONFIG_PROFILE / environment
    wh = os.environ["DATABRICKS_WAREHOUSE_ID"]
    os.makedirs(a.out, exist_ok=True)
    for name, q in QUERIES.items():
        cols, rows = fetch(w, wh, q.format(fq=a.fq))
        with open(os.path.join(a.out, f"{name}.csv"), "w", newline="") as f:
            wr = csv.writer(f); wr.writerow(cols); wr.writerows(rows)
        print(f"{name}.csv: {len(rows)} rows")


if __name__ == "__main__":
    main()
