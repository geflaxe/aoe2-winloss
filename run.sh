#!/usr/bin/env bash
# Convenience launcher (Linux/macOS). Runs the counter from this directory.
set -euo pipefail
cd "$(dirname "$0")"
exec python3 aoe2-winloss "$@"
