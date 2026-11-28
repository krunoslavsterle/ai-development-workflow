#!/usr/bin/env bash
# Illustrative filter and TRX report for the integration candidate.
set -euo pipefail
mkdir -p TestResults
report_dir=$(mktemp -d "$PWD/TestResults/integration-XXXXXX")
status=0
dotnet test ExampleBilling.sln --nologo --filter "Category=Integration" \
  --logger "trx;LogFilePrefix=integration" --results-directory "$report_dir" || status=$?
python3 - "$report_dir" "${AIDF_RESULT_FILE:?run through aidf}" <<'PY'
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

reports = sorted(Path(sys.argv[1]).glob("*.trx"))
if not reports:
    raise SystemExit("dotnet did not produce integration test results")
summary = {"tests_total": 0, "tests_failed": 0, "tests_skipped": 0}
for report in reports:
    counters = ET.parse(report).getroot().find("{*}ResultSummary/{*}Counters")
    if counters is None:
        raise SystemExit(f"Missing TRX counters in {report}")
    total = int(counters.attrib["total"])
    executed = int(counters.attrib["executed"])
    passed = int(counters.attrib["passed"])
    summary["tests_total"] += total
    summary["tests_failed"] += executed - passed
    summary["tests_skipped"] += total - executed
Path(sys.argv[2]).write_text(json.dumps(summary), encoding="utf-8")
PY
exit "$status"
