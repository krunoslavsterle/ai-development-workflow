#!/usr/bin/env bash
# ILLUSTRATIVE: build the solution; nonzero exit on compiler errors.
set -euo pipefail
dotnet build ExampleBilling.sln --nologo -warnaserror
