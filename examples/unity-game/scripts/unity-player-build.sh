#!/usr/bin/env bash
# ILLUSTRATIVE: calls a project build method (Editor/BuildScript.cs) in batchmode.
set -euo pipefail
"${UNITY_PATH:?set UNITY_PATH to the Unity editor binary}" -batchmode -nographics -quit \
  -projectPath "$PWD" -executeMethod BuildScript.BuildPlayer -logFile -
