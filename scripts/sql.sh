#!/bin/zsh
# usage: DATABRICKS_CONFIG_PROFILE=<profile> DATABRICKS_WAREHOUSE_ID=<id> sql.sh "<statement>"
P=${DATABRICKS_CONFIG_PROFILE:?set DATABRICKS_CONFIG_PROFILE}
WH=${DATABRICKS_WAREHOUSE_ID:?set DATABRICKS_WAREHOUSE_ID}
databricks -p $P api post /api/2.0/sql/statements --json "$(python3 -c 'import json,sys; print(json.dumps({"warehouse_id":sys.argv[1],"statement":sys.argv[2],"wait_timeout":"50s","on_wait_timeout":"CONTINUE"}))' $WH "$1")" | python3 -c '
import sys,json; d=json.load(sys.stdin); s=d.get("status",{}); print(s.get("state"), s.get("error",{}).get("message","")[:800])
r=d.get("result",{}).get("data_array") or []
cols=[c["name"] for c in d.get("manifest",{}).get("schema",{}).get("columns",[])]
cols and print(cols)
[print(x) for x in r[:200]]
d.get("statement_id") and s.get("state") in ("PENDING","RUNNING") and print("statement_id", d["statement_id"])'
