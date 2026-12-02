#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
action="${1:-status}"
if [[ $# -gt 0 ]]; then shift; fi
context="${DEMO_CONTEXT:-kubernetes-admin@asalleh-h200-k8s}"
execute=false
while [[ $# -gt 0 ]]; do
  case "$1" in
    --context) context="${2:?Specify a Kubernetes context}"; shift 2 ;;
    --execute) execute=true; shift ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done
case "$action" in
  status|verify|restart|infer|logs|run) ;;
  *) echo "Usage: $0 {status|verify|restart|infer|logs|run} [--context CONTEXT] [--execute]" >&2; exit 1 ;;
esac
if [[ "$action" =~ ^(run|restart)$ && "$execute" != true ]]; then
  echo "Preview: verify the snapshot, replace only the serving target Pod, and time its verified restore."
  if [[ "$action" == run ]]; then echo "Then send a chat request through the frontend."; fi
  echo "Context: $context. Add --execute to continue."
  exit 0
fi
for dependency in kubectl jq curl; do
  command -v "$dependency" >/dev/null || { echo "Missing dependency: $dependency" >&2; exit 1; }
done
namespace=demo-dynamo-cold-start
dgd=qwen3-0-6b
selector="nvidia.com/dynamo-graph-deployment-name=$dgd,nvidia.com/dynamo-component=Worker,!nvidia.com/snapshot-job"
timeout="${DEMO_TIMEOUT:-600}"
port="${DEMO_PORT:-18001}"
model="${DEMO_MODEL:-Qwen/Qwen3-0.6B}"
[[ "$timeout" =~ ^[1-9][0-9]*$ ]] || { echo 'DEMO_TIMEOUT must be positive seconds.' >&2; exit 1; }
[[ "$port" =~ ^[1-9][0-9]*$ ]] && ((port <= 65535)) || { echo 'DEMO_PORT must be 1–65535.' >&2; exit 1; }
kube() {
  local request_timeout=20s
  if [[ "$1" == wait || "$1" == delete ]]; then request_timeout="$((timeout + 30))s"; fi
  kubectl --context="$context" --request-timeout="$request_timeout" -n "$namespace" "$@"
}
# Require exactly one active serving target; never select a donor or capture Pod.
target() {
  kube get pods -l "$selector" -o json | jq -er '
    [.items[] | select(.metadata.deletionTimestamp == null)] |
    if length == 1 then .[0].metadata.name else error("Expected one active target Pod") end'
}
verify() {
  kube wait "dgd/$dgd" --for='jsonpath={.status.checkpoints.Worker.ready}=true' --timeout="${timeout}s"
  artifact="$(kube get dgd "$dgd" -o jsonpath='{.status.checkpoints.Worker.checkpointName}')"
  [[ -n "$artifact" ]] || { echo 'No snapshot artifact recorded.' >&2; exit 1; }
  kube wait --for=create pod -l "$selector" --timeout="${timeout}s"
  pod="$(target)"
  local restore_deadline=$((SECONDS + timeout)) state failure
  while :; do
    state="$(kube get pod "$pod" -o json)"
    failure="$(jq -r '[.status.conditions[]? | select(.type == "nvidia.com/Restored" and
      .status == "False" and (.reason | test("Failed|Incompatible|Rejected|Error"))) |
      "\(.reason): \(.message)"] | join("; ")' <<<"$state")"
    [[ -z "$failure" ]] || { echo "FAIL: $pod: $failure" >&2; return 1; }
    if jq -e 'any(.status.containerStatuses[]?; .restartCount > 0) or
      (.status.phase == "Failed")' <<<"$state" >/dev/null; then
      echo "FAIL: $pod failed or restarted; inspect its restore condition and logs." >&2; return 1
    fi
    if jq -e 'any(.status.conditions[]?; .type == "Ready" and .status == "True") and
      any(.status.conditions[]?; .type == "nvidia.com/Restored" and .status == "True")' \
      <<<"$state" >/dev/null; then break; fi
    if (( SECONDS >= restore_deadline )); then echo "Timed out waiting for $pod to restore and become ready." >&2; return 1; fi
    sleep 1
  done
  kube get pod "$pod" -o json | jq -e --arg artifact "$artifact" '
    .metadata.annotations["nvidia.com/restore-from"] == $artifact and
    any(.status.conditions[]?; .type == "nvidia.com/Restored" and .status == "True") and
    all(.status.containerStatuses[]?; .restartCount == 0)' >/dev/null || {
      echo "FAIL: $pod has mismatched restore evidence or a container restart." >&2; exit 1;
    }
  echo "Verified: $pod restored from $artifact"
}
restart() {
  verify
  old_pod="$pod"
  restart_started=$SECONDS
  kube delete pod "$old_pod" --wait=true --timeout="${timeout}s"
  deadline=$((SECONDS + timeout))
  while :; do
    pod="$(target 2>/dev/null || true)"
    if [[ -n "$pod" && "$pod" != "$old_pod" ]]; then break; fi
    if (( SECONDS >= deadline )); then echo 'Timed out waiting for the replacement Pod.' >&2; exit 1; fi
    sleep 1
  done
  verify
  restore_seconds=$((SECONDS - restart_started))
}
infer() {
  temp_dir="$(mktemp -d "${TMPDIR:-/tmp}/dynamo-cold-start.XXXXXX")"
  kubectl --context="$context" -n "$namespace" port-forward "svc/$dgd-frontend" \
    "$port:8000" --address=127.0.0.1 >"$temp_dir/forward.log" 2>&1 &
  forward_pid=$!
  connected=false
  for ((attempt = 0; attempt < 30; attempt++)); do
    if ! kill -0 "$forward_pid" 2>/dev/null; then cat "$temp_dir/forward.log" >&2; return 1; fi
    if grep -q "Forwarding from 127.0.0.1:$port -> 8000" "$temp_dir/forward.log" && \
      curl --fail --silent --connect-timeout 1 --max-time 2 "http://127.0.0.1:$port/live" >/dev/null; then
      connected=true; break
    fi
    sleep 1
  done
  [[ "$connected" == true ]] || { cat "$temp_dir/forward.log" >&2; echo 'Frontend connection timed out.' >&2; return 1; }
  jq -n --arg model "$model" '{model:$model,messages:[{role:"user",content:"Say hello in one sentence."}],
    max_tokens:256,stream:false,temperature:0,chat_template_kwargs:{enable_thinking:false}}' >"$temp_dir/request.json"
  elapsed="$(curl --fail-with-body --silent --show-error --connect-timeout 5 --max-time 120 \
    "http://127.0.0.1:$port/v1/chat/completions" -H 'Content-Type: application/json' \
    --data-binary "@$temp_dir/request.json" -o "$temp_dir/response.json" -w '%{time_total}')" || {
      cat "$temp_dir/response.json" >&2 2>/dev/null || true; return 1;
    }
  jq -e '.error == null and (.choices | length > 0) and
    ((.choices[0].message.content // .choices[0].message.reasoning_content // "") | length > 0)' \
    "$temp_dir/response.json" >/dev/null || {
      echo 'FAIL: inference returned no generated text.' >&2; cat "$temp_dir/response.json" >&2; return 1;
    }
  jq -r '.choices[0].message | .content // .reasoning_content' "$temp_dir/response.json"
  request_seconds="$elapsed"
}
timings() {
  local rule='+--------------------------------------+----------------+'
  printf '\n%s\n' "$rule"
  printf '| %-36s | %14s |\n' 'Measurement' 'Duration'
  printf '%s\n' "$rule"
  if [[ -n "${restore_seconds:-}" ]]; then
    printf '| %-36s | %14s |\n' 'Restart to verified readiness' "${restore_seconds}s"
  fi
  if [[ -n "${request_seconds:-}" ]]; then
    printf '| %-36s | %14s |\n' 'Chat request (complete response)' "${request_seconds}s"
  fi
  if [[ -n "${total_seconds:-}" ]]; then
    printf '| %-36s | %14s |\n' 'Restart to successful response' "${total_seconds}s"
  fi
  printf '%s\n' "$rule"
  echo 'Initial snapshot capture excluded; request time is not time to first token.'
}
forward_pid=
temp_dir=
cleanup() {
  if [[ -n "$forward_pid" ]]; then kill "$forward_pid" 2>/dev/null || true; wait "$forward_pid" 2>/dev/null || true; fi
  if [[ -n "$temp_dir" ]]; then rm -rf "$temp_dir"; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
case "$action" in
  status)
    kube get jobs,pvc,dgd,pods
    kube get snapshotjobs,podsnapshots
    ;;
  verify) verify ;;
  restart) restart; timings ;;
  infer) verify; infer; timings ;;
  logs)
    kube logs -l "nvidia.com/dynamo-graph-deployment-name=$dgd,nvidia.com/dynamo-component in (Worker,Donor)" \
      -c main --prefix --tail=100 --max-log-requests=10
    ;;
  run)
    restart
    infer
    total_seconds=$((SECONDS - restart_started))
    timings
    echo 'Use ./demo.sh logs to inspect ModelExpress transfer evidence; restore alone does not prove P2P.'
    ;;
esac
