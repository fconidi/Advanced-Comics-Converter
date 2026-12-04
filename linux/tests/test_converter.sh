#!/bin/bash
set -euo pipefail

TEST_DIRECTORY=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
exec python3 "$TEST_DIRECTORY/test_converter.py" "$@"
