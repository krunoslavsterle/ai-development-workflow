#!/usr/bin/env bash
# ILLUSTRATIVE: runs EditMode tests and writes XML results for aidf to parse.
set -euo pipefail
mkdir -p Logs/TestResults
"${UNITY_PATH:?set UNITY_PATH to the Unity editor binary}" -batchmode -nographics \
  -projectPath "$PWD" -runTests -testPlatform EditMode \
  -testResults "Logs/TestResults/editmode-$(date +%s).xml" -logFile -
