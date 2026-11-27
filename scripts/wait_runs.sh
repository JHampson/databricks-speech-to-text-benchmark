#!/bin/zsh
# usage: wait_runs.sh run_id...   -- polls until all runs terminate, prints result + error
P=${DATABRICKS_CONFIG_PROFILE:?set DATABRICKS_CONFIG_PROFILE}
rc=0
for r in "$@"; do
  while true; do
    s=$(databricks -p $P jobs get-run $r -o json | python3 -c "import sys,json;d=json.load(sys.stdin);s=d['state'];print(s['life_cycle_state'], s.get('result_state',''), s.get('state_message','')[:300])")
    case "$s" in "TERMINATED SUCCESS"*) echo "$r: $s"; break;;
                 TERMINATED*|INTERNAL_ERROR*|SKIPPED*) echo "$r: $s"; rc=1; break;; esac
    sleep 30
  done
done
exit $rc
