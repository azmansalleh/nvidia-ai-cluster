#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -eu
mode=${1:-}
case "$mode" in
  fault|recover|burst|quarantine) ;;
  *) echo 'Expected fault, recover, burst, or quarantine' >&2; exit 1 ;;
esac
: "${NODE_NAME:?The pod must have a node name}"
if [ "$NODE_NAME" != node002 ]; then
  echo 'The demo publisher must run on node002.' >&2
  exit 1
fi
DEMO_TOKEN=$(cat /var/run/demo-token/token)
test -n "$DEMO_TOKEN"
export DEMO_TOKEN
sequence=0
checks='xid ecc thermal nvlink nic pcie'
pending=''

publish() {
  healthy=$1
  category=$2
  sequence=$((sequence + 1))
  component=GPU
  level=WARN
  strategy=2
  case "$category" in
    xid) check=DemoGPUWarning; code=13; level=ERROR
      detail="simulated GPU memory access warning, sample=$sequence" ;;
    ecc) check=DemoECCWarning; code=DEMO_CORRECTABLE_ECC
      detail="simulated corrected memory errors=$((sequence % 7 + 1))" ;;
    thermal) check=DemoThermalWarning; code=DEMO_THERMAL_MARGIN
      detail="simulated thermal margin=$((sequence % 5 + 1))C" ;;
    nvlink) check=DemoNVLinkWarning; code=DEMO_NVLINK_RETRY
      detail="simulated NVLink retries=$((sequence % 9 + 2))" ;;
    nic) check=DemoNICWarning; code=DEMO_NIC_LINK_FLAP; component=NIC; level=ERROR
      detail="simulated NIC link flaps=$((sequence % 3 + 1))" ;;
    pcie) check=DemoPCIeWarning; code=DEMO_PCIE_REPLAY; component=PCIe
      detail="simulated PCIe replay count=$((sequence % 11 + 1))" ;;
    quarantine) check=DemoNodeQuarantine; code=DEMO_QUARANTINE; strategy=1
      detail='demo node quarantine, action=cordon+NoSchedule' ;;
    *) echo 'Unknown synthetic check' >&2; exit 1 ;;
  esac
  state=warning
  if [ "$healthy" = true ]; then state=recovery; level=INFO; fi
  id=$(cat /proc/sys/kernel/random/uuid)
  timestamp=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  message="Synthetic $state: $detail; repair=NONE"
  payload=$(printf '{"version":1,"events":[{"version":1,"agent":"nvsentinel-resilience-demo","componentClass":"%s","checkName":"%s","isFatal":false,"isHealthy":%s,"recommendedAction":0,"errorCode":["%s"],"drainOverrides":{"skip":true},"processingStrategy":%s,"generatedTimestamp":"%s","nodeName":"%s","id":"%s","message":"%s"}]}' \
    "$component" "$check" "$healthy" "$code" "$strategy" "$timestamp" "$NODE_NAME" "$id" "$message")
  # Header expansion keeps the token out of argv and logs.
  if ! grpcurl -plaintext -connect-timeout 5 -max-time 20 -expand-headers \
    -H 'authorization: Bearer ${DEMO_TOKEN}' -H "idempotency-key: $id" \
    -import-path /demo -proto health_event.proto -d "$payload" \
    unix:///var/run/nvsentinel/nvsentinel.sock datamodels.PlatformConnector/HealthEventOccurredV1 >/dev/null; then
    printf 'time=%s level=ERROR node=%s check=%s status=publish_failed\n' "$timestamp" "$NODE_NAME" "$check" >&2
    exit 1
  fi
  printf 'time=%s level=%s node=%s check=%s code=%s state=%s synthetic=true repair=NONE message="%s"\n' \
    "$timestamp" "$level" "$NODE_NAME" "$check" "$code" "$state" "$message"
}

repeat_warning() {
  repeat=0
  while [ "$repeat" -lt "$2" ]; do
    publish false "$1"
    pending="$pending $1"
    repeat=$((repeat + 1))
  done
}

# Match each accepted occurrence with one recovery report in the same burst.
recover_check() {
  remaining=''
  for pending_category in $pending; do
    if [ "$pending_category" = "$1" ]; then
      publish true "$1"
    else
      remaining="$remaining $pending_category"
    fi
  done
  pending=$remaining
}

case "$mode" in
  fault) for category in $checks; do publish false "$category"; done ;;
  quarantine) publish false quarantine ;;
  recover)
    # Release the node first, then clear the six monitoring checks.
    publish true quarantine
    for category in $checks; do publish true "$category"; done
    ;;
  burst)
    # Fixed waves make each presentation repeatable; counts and timing vary by check.
    repeat_warning xid 1
    sleep 5
    repeat_warning ecc 3; repeat_warning thermal 1
    sleep 9
    repeat_warning xid 2; repeat_warning nvlink 2
    sleep 6
    repeat_warning nic 1; repeat_warning pcie 2; repeat_warning ecc 1
    sleep 10
    repeat_warning thermal 3; repeat_warning nvlink 1
    sleep 7
    repeat_warning xid 4; repeat_warning ecc 2; repeat_warning nic 2
    sleep 11
    recover_check ecc; recover_check thermal
    sleep 5
    repeat_warning pcie 3; repeat_warning nvlink 2
    sleep 9
    recover_check xid; recover_check nic
    sleep 7
    repeat_warning xid 1; repeat_warning thermal 2
    sleep 10
    recover_check nvlink; recover_check pcie
    sleep 8
    for category in $checks; do recover_check "$category"; done
    test -z "$pending"
    ;;
esac
