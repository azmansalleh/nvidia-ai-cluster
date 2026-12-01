#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
action="${1:-}"
if [[ $# -gt 0 ]]; then shift; fi
context="${DEMO_CONTEXT:-kubernetes-admin@asalleh-h200-k8s}"
execute=false
while [[ $# -gt 0 ]]; do
  case "$1" in
    --context) context="${2:?Specify a Kubernetes context}"; shift 2 ;;
    --execute) execute=true; shift ;;
    *) echo "Unknown argument: $1" >&2; exit 1 ;;
  esac
done
if [[ -z "$context" || ! "$action" =~ ^(fault|recover|burst|quarantine|status|logs)$ ]]; then
  echo "Usage: $0 {fault|recover|burst|quarantine|status|logs} [--context CONTEXT] [--execute]" >&2
  exit 1
fi
kube() { kubectl --context="$context" --request-timeout=20s "$@"; }
namespace=demo-nvsentinel-resilience
if [[ "$action" == status ]]; then
  kube get nodes
  kube -n nvsentinel get pods
  kube -n "$namespace" get jobs
  exit 0
fi
if [[ "$action" == logs ]]; then
  kube -n "$namespace" logs -l app.kubernetes.io/name=resilience-publisher --prefix --tail=60
  exit 0
fi
name="resilience-$action-$(date +%s)-$RANDOM"
if [[ "$execute" != true ]]; then
  printf 'kubectl --context=%q -n %q create job %q --from=cronjob/resilience-%q\n' "$context" "$namespace" "$name" "$action"
  exit 0
fi
active=$(kube -n nvsentinel get deployments -o custom-columns=NAME:.metadata.name,REPLICAS:.spec.replicas --no-headers |
  awk '$1 ~ /^(node-drainer|fault-remediation|janitor|janitor-provider|lifecycle-manager)$/ && $2 != "0" {print $1}')
if [[ -n "$active" ]]; then
  printf 'This demo requires drain and repair controllers to be stopped:\n%s\n' "$active" >&2
  exit 1
fi
if [[ "$action" == quarantine ]]; then
  kube -n nvsentinel rollout status deployment/fault-quarantine --timeout=60s --request-timeout=65s
fi
if [[ "$(kube -n "$namespace" get cronjob "resilience-$action" -o jsonpath='{.spec.suspend}')" != true ]]; then
  echo 'The publisher CronJob must remain suspended.' >&2
  exit 1
fi
# Keep Jobs independent of CronJob history cleanup; the Job TTL removes them.
kube -n "$namespace" create job "$name" --from="cronjob/resilience-$action" --dry-run=client -o json |
  python3 -c 'import json,sys; j=json.load(sys.stdin); j["metadata"].pop("ownerReferences",None); json.dump(j,sys.stdout)' |
  kube -n "$namespace" create -f -
if ! kube -n "$namespace" wait "job/$name" --for=jsonpath='{.status.conditions[0].status}'=True --timeout=300s --request-timeout=310s; then
  kube -n "$namespace" logs "job/$name" --tail=30 || true
  exit 1
fi
kube -n "$namespace" logs "job/$name" --tail=80
if [[ "$(kube -n "$namespace" get "job/$name" -o jsonpath='{.status.succeeded}')" != 1 ]]; then
  echo 'The publisher Job failed. See its logs above.' >&2
  exit 1
fi
if [[ "$action" == quarantine || "$action" == recover ]]; then
  echo 'Report accepted. NVSentinel updates the node asynchronously; watch the quarantine panels.'
  kube get node node002 -o 'custom-columns=NODE:.metadata.name,CORDONED:.spec.unschedulable,TAINTS:.spec.taints'
fi
