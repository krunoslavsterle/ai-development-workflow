#!/usr/bin/env bash
# ILLUSTRATIVE: integration tests; writes counts for aidf through $AIDF_RESULT_FILE.
set -uo pipefail
dotnet test ExampleBilling.sln --nologo --filter "Category=Integration" --logger "trx;LogFileName=it.trx" \
  --results-directory TestResults/integration
status=$?
python3 - "$AIDF_RESULT_FILE" <<'PY'
import glob, json, sys, xml.etree.ElementTree as ET
ns = {"t": "http://microsoft.com/schemas/VisualStudio/TeamTest/2010"}
files = glob.glob("TestResults/integration/*.trx")
if files:
    counters = ET.parse(files[0]).getroot().find("t:ResultSummary/t:Counters", ns)
    json.dump({"tests_total": int(counters.get("total")), "tests_failed": int(counters.get("failed"))},
              open(sys.argv[1], "w"))
PY
exit $status
