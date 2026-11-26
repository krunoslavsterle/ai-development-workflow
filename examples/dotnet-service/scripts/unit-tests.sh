#!/usr/bin/env bash
# ILLUSTRATIVE: unit tests with JUnit XML output (requires the JunitXml.TestLogger package
# in test projects). aidf reads counts and failures from TestResults/unit/*.xml.
set -euo pipefail
rm -rf TestResults/unit
dotnet test ExampleBilling.sln --nologo --no-build --filter "Category!=Integration" \
  --logger "junit;LogFilePath=$PWD/TestResults/unit/{assembly}.xml"
