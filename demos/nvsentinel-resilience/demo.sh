#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
for interpreter in python3.13 python3.12 python3.11 python3; do
  if command -v "$interpreter" >/dev/null && "$interpreter" -c 'import tomllib' 2>/dev/null; then
    exec "$interpreter" "$(dirname "${BASH_SOURCE[0]}")/scripts/demo.py" "$@"
  fi
done
echo "Python 3.11 or later is required." >&2
exit 1
