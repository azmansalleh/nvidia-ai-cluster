#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -eu
case "${1:-}" in
  fault) healthy=false ;;
  recover) healthy=true ;;
  *) echo 'Expected fault or recover' >&2; exit 1 ;;
esac
: "${NODE_NAME:?The pod must have a node name}"
id=$(cat /proc/sys/kernel/random/uuid)
timestamp=$(date -u +%Y-%m-%dT%H:%M:%SZ)
DEMO_TOKEN=$(cat /var/run/demo-token/token)
test -n "$DEMO_TOKEN"
export DEMO_TOKEN
# Header expansion occurs inside grpcurl, so the token never enters argv or logs.
grpcurl -plaintext -connect-timeout 5 -max-time 20 -expand-headers \
  -H 'authorization: Bearer ${DEMO_TOKEN}' \
  -H "idempotency-key: $id" \
  -import-path /demo -proto health_event.proto \
  -d "{\"version\":1,\"events\":[{\"version\":1,\"agent\":\"nvsentinel-resilience-demo\",\"componentClass\":\"GPU\",\"checkName\":\"DemoGPUWarning\",\"isFatal\":false,\"isHealthy\":$healthy,\"recommendedAction\":0,\"processingStrategy\":1,\"generatedTimestamp\":\"$timestamp\",\"nodeName\":\"$NODE_NAME\",\"id\":\"$id\",\"message\":\"Synthetic monitoring demo: $1; no hardware fault or repair\"}]}" \
  unix:///var/run/nvsentinel/nvsentinel.sock datamodels.PlatformConnector/HealthEventOccurredV1
printf 'Published %s for %s (healthy=%s, fatal=false, repair=NONE)\n' "$1" "$NODE_NAME" "$healthy"
