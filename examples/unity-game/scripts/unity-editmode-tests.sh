#!/usr/bin/env bash
# Illustrative EditMode batch invocation with NUnit counts for AIDF.
set -euo pipefail
mkdir -p Logs/TestResults
report_dir=$(mktemp -d "$PWD/Logs/TestResults/editmode-XXXXXX")
status=0
"${UNITY_PATH:?set UNITY_PATH to the Unity editor binary}" -batchmode -nographics \
  -projectPath "$PWD" -runTests -testPlatform EditMode \
  -testResults "$report_dir/results.xml" -logFile - || status=$?
if [[ -s "$report_dir/results.xml" ]]; then
  python3 - "$report_dir/results.xml" "${AIDF_RESULT_FILE:?run through aidf}" <<'PY'
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

run = ET.parse(sys.argv[1]).getroot()
if run.tag != "test-run":
    raise SystemExit("Expected NUnit 3 test-run XML")
passed, failed, skipped, inconclusive = (int(run.attrib[key]) for key in
                                        ("passed", "failed", "skipped", "inconclusive"))
counts = {
    "tests_total": passed + failed + skipped + inconclusive,
    "tests_failed": failed,
    "tests_skipped": skipped + inconclusive,
}
if run.get("result") != "Passed" and not failed and not skipped and not inconclusive:
    raise SystemExit(f"Unexpected NUnit run result: {run.get('result')}")
Path(sys.argv[2]).write_text(json.dumps(counts), encoding="utf-8")
PY
elif (( status == 0 )); then
  echo "Unity did not produce an EditMode result" >&2
  exit 1
fi
exit "$status"
