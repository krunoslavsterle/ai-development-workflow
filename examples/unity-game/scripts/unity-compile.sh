#!/usr/bin/env bash
# ILLUSTRATIVE: adapt UNITY_PATH and flags to your Unity version and CI setup.
set -euo pipefail
"${UNITY_PATH:?set UNITY_PATH to the Unity editor binary}" -batchmode -nographics -quit \
  -projectPath "$PWD" -logFile -
