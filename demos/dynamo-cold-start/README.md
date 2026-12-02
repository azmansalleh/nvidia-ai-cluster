# Dynamo cold-start demo

Serve Qwen3-0.6B with a ModelExpress donor on `node002` and a Snapshot-enabled vLLM
worker on `node001`, behind one Dynamo frontend. All resources are in `manifests/`.

| File | Purpose |
| --- | --- |
| `manifests/qwen3-0-6b.yaml` | DynamoGraphDeployment: frontend, ModelExpress source and Snapshot-enabled target |
| `manifests/redis.yaml` | Redis discovery |
| `manifests/modelexpress.yaml` | ModelExpress server |
| `manifests/model-download.yaml` | Two node-local model-cache PVCs and model-download Jobs |
| `manifests/kustomization.yaml` | Installs the complete demo in `demo-dynamo-cold-start` |

The manifests define the resources. The small `demo.sh` script handles the live
demo actions: status, restart timing, restore verification, inference and logs.
It does not apply manifests, change replica counts or remove deployments.

**Combined runtime validation is still pending.** ModelExpress's live transport
state must be released before Snapshot capture and rebuilt after restore. The
configuration enables both features, but the YAML alone does not prove that the
runtime connects their lifecycle hooks. Confirm capture, restore, inference and
peer transfers before presenting a combined speedup.

## Prerequisites

- Dynamo platform 1.6.2 with checkpoint integration enabled, plus the separately
  installed Snapshot **0.2.0** operator and healthy agents on both nodes. Match
  the version in Dynamo 1.6.2's [platform chart](https://github.com/ai-dynamo/dynamo/blob/v1.6.2/deploy/helm/charts/platform/Chart.yaml).
- One free, matching full GPU on each node, supported drivers and Snapshot privileges.
  Each replica stays on one node (TP=1). ModelExpress transfers between nodes;
  this does not checkpoint a replica spanning multiple nodes.
- A working NIXL transport. If the RDMA device plugin requires an allocation, add
  the advertised device resource to both workers' requests and limits.
- Access to Dynamo vLLM runtime 1.6.2, ModelExpress server 0.7.0 and Hugging Face.
- `local-path` storage for two 8 GiB model caches. The Jobs and workers must use
  matching node selectors. Snapshot artifact storage is separate; verify its
  access mode and capacity. The platform's existing 10 GiB local-path allocation
  needs checking against Snapshot's shared-storage requirements.

The default model is small to keep setup manageable. Its weight-loading time may
be too short to show a large ModelExpress benefit. A larger model requires updating
the model references, cache sizes, GPU memory settings and Snapshot artifact capacity.

## Deploy

Resource names use the model or service: DGD `qwen3-0-6b` (worker Pod prefix
`qwen3-0-6b-worker`, donor prefix `qwen3-0-6b-donor`), Redis `redis`, ModelExpress
`modelexpress`, and Jobs `model-download-target` / `model-download-donor`.
The existing model-cache PVC names are retained to reuse downloaded data.

When syncing this rename into an existing deployment, Argo CD replaces the old DGD,
Redis resources and download Jobs. The replacement workers need the old workers'
GPUs and CPU reservations to be released. If sync stalls waiting for resources,
prune the old `dynamo-modelexpress-snapshot` DGD through Argo CD, then retry the
sync. The renamed DGD creates a new checkpoint; allow capture to complete before
running the demo script. Do not delete the model-cache PVCs.


Set `enabled: "true"` in `config.yaml`, commit and push. The existing demo
ApplicationSet installs this directory's `manifests/` into its own namespace.
The demo ships disabled.

Unlike the previous runner-based layout, enabling it now creates the DGD and starts
GPU workloads. Argo CD first runs the download Jobs, then reconciles the DGD after
both Jobs complete. PVCs share the Jobs' sync wave so `WaitForFirstConsumer` storage
can bind. Completed Jobs remain present for GitOps and their logs remain inspectable.

The Jobs download `Qwen/Qwen3-0.6B` at `main`. Before a reproducible comparison,
replace `main` in both Jobs with the same model commit SHA and add `--revision`
with that SHA to both GPU workers' argument lists. To change an existing Job's
download arguments, delete that Job and let Argo CD recreate it; Job templates are
immutable. The workers load from their prepared caches with Hugging Face offline.

```bash
kubectl kustomize manifests
kubectl -n demo-dynamo-cold-start get jobs,pvc,dgd,pods
kubectl -n demo-dynamo-cold-start get snapshotjobs,podsnapshots
```

The DGD remains visible after startup. There is no automatic end-of-demo deletion.
The donor and capture start independently: if capture initializes before a usable
ModelExpress source is published, it may load from disk. Inspect capture logs;
do not count that as a successful P2P transfer.

## Restore rejected for a GPU UUID mount; donor rollout pending

The observed checkpoint completed, but the destination Pod had
`nvidia.com/Restored=False`, reason `RestoreIncompatible`, with
`mount: source /run/nvidia-container-devices/GPU-..., target missing`.
The capture and restore received different physical GPUs. The GPU device plugin
was configured with `DEVICE_LIST_STRATEGY=cdi-cri,cdi-annotations,volume-mounts`;
the UUID-specific mount from `volume-mounts` failed Snapshot's mount compatibility
check. This is a platform compatibility issue, not a startup timeout.

`manifests/gpu-device-plugin-cdi.patch.json` is a **manual, cluster-wide** repair
candidate, deliberately excluded from `kustomization.yaml`. It removes only
`volume-mounts`, retaining the existing CDI injection routes. Its tests guard the
exact ClusterPolicy environment entry observed during diagnosis; inspect the
policy first if a test fails. NVIDIA documents these injection options in the
[device plugin configuration](https://github.com/NVIDIA/k8s-device-plugin/blob/v0.19.3/README.md#configuration-option-details).

```bash
kubectl --context=kubernetes-admin@asalleh-h200-k8s patch clusterpolicy cluster-policy \
  --type=json --patch-file manifests/gpu-device-plugin-cdi.patch.json
kubectl --context=kubernetes-admin@asalleh-h200-k8s -n gpu-operator \
  rollout status daemonset/nvidia-device-plugin-daemonset --timeout=180s
```

Persist the same `devicePlugin.env` setting in the GPU Operator Helm values used
to manage the cluster; patching the ClusterPolicy alone does not update Helm's
saved release configuration. This changes new GPU allocations cluster-wide and
requires validation. Do not edit the captured inventory in `aicr/snapshot.yaml`
as a substitute for updating the deployment configuration.

After the plugin rollout, **recapture**: the old artifact still contains its
original mount layout. The existing donor rollout also cannot surge: `node002`
currently advertises one GPU, held by the old donor. Node health labels report one
GPU present versus two expected; investigate the missing GPU separately.
Deleting only the old donor Pod would let its old Deployment recreate it.

For this demo, use a maintenance window and temporarily pause automated sync of
its Argo CD Application. Delete the demo DGD and wait for its worker/donor child
workloads to terminate. Remove only this demo's old SnapshotJobs and PodSnapshots,
then sync the demo Application to recreate the DGD and capture on the CDI-only
allocation path. Restore the Application's previous automatic-sync policy.
Keep the model-download Jobs, Redis, ModelExpress, cache PVCs and shared Snapshot
storage intact. This clean recreation avoids old and replacement donors competing
for the one available GPU. Confirm the old UUID mount error is gone, then run
`./demo.sh verify` and `./demo.sh infer` before measuring timings. Further
ModelExpress transport lifecycle issues may become visible after this gate passes.

## UCX failure during CUDA graph capture

If a checkpoint Pod exits with `cuStreamSynchronize(*stream) failed: operation
not permitted when stream is capturing`, the failure happened during vLLM engine
initialization, before Snapshot could capture the application. The observed run
loaded model weights and published ModelExpress metadata, then crashed while
capturing CUDA graphs with UCX activity in the background.

Both worker argument lists use `--compilation-config '{"cudagraph_mode":"NONE"}'`
as a workaround to validate. This disables CUDA graphs while retaining
`torch.compile`; it can affect serving latency and throughput. Keep this setting
identical in any baseline comparison. Snapshot still captures initialized model
and compiled state, but this configuration cannot demonstrate skipping CUDA graph
capture on restore. Successful capture, restore and inference remain required
before presenting timings or claiming combined lifecycle support.

Sync the changed DGD and wait for its newly generated checkpoint. Changing engine
arguments should produce a new checkpoint identity; the failed checkpoint has
exhausted its retries, so restarting its container is insufficient. Do not delete
shared snapshot storage or model-cache PVCs. After the replacement target is
ready, run `./demo.sh verify` followed by `./demo.sh infer`.

## Missing restore context after restore

If the worker reports `snapshot restore context file not found:
/snapshot-control/restore-context.json`, check the platform versions before
changing worker arguments. Dynamo 1.6.2 expects Snapshot 0.2.0. Snapshot 0.3.0
replaces the destination command with a restore proxy, bypassing Dynamo's standby
entrypoint that writes the new Pod's restore-time environment. The Pod can report
`nvidia.com/Restored=True` while the application fails afterward. See Snapshot
0.3.0's [restore contract](https://github.com/ai-dynamo/snapshot/blob/v0.3.0/docs/reference/restore-pod-contract.md).

The platform Application in `../../manifests/012-snapshot/application.yaml` and
`../../manifests/recipe.yaml` are pinned to 0.2.0. Sync the platform change and wait
for its operator and all node agents to use 0.2.0. This changes the shared Snapshot
installation; coordinate other Snapshot workloads before rolling it back. Treat
checkpoints captured with 0.3.0 as requiring a fresh capture on the matched stack
rather than assuming backward artifact compatibility. Recreate this demo's
checkpoint through the DGD controller, then replace the failed serving Pod.
Keep shared platform storage and unrelated snapshots intact.

Run `./demo.sh verify` and a successful `./demo.sh infer` before timing restores.
Do not create an empty context file: it must contain the new Pod's resolved
environment, not the environment saved in the checkpoint.

## Run the live demo

Requires `bash`, `kubectl`, `jq` and `curl`. Enable and sync the demo through GitOps
first, then run these commands from this directory:

```bash
./demo.sh status                 # Show the deployed resources and snapshot state.
./demo.sh verify                 # Check readiness, restore condition and artifact identity.
./demo.sh run                    # Preview the live demo without contacting the cluster.
./demo.sh run --execute          # Restart the target, time the restore, then send a request.
```

`run --execute` verifies the existing snapshot and target before replacing only the
serving target Pod. It excludes the capture Pod and donor, waits for a different
replacement Pod, verifies its restore evidence and sends a chat request through a
temporary local port forward. The DGD, donor and snapshot remain available afterward.
The port forward is stopped on exit.

Individual actions are also available:

```bash
./demo.sh restart --execute      # Time a verified restore without sending a request.
./demo.sh infer                  # Verify the target and send a request without restarting it.
./demo.sh logs                   # Show source, target and retained capture Pod logs.
```

The default context is `kubernetes-admin@asalleh-h200-k8s`. Override it with
`--context YOUR_CONTEXT` or `DEMO_CONTEXT`. `DEMO_TIMEOUT` sets each wait timeout in
seconds (default 600); `DEMO_PORT` sets the local forwarding port (default 18001).
If you change the model in the manifests, set `DEMO_MODEL` to its serving name.

The script prints an ASCII timing table with restart-to-verified-readiness time,
request duration and total restart-to-successful-response time. `restart` and
`infer` print only the timing they measure. Restore and total times have whole-second
resolution; request time retains the precision reported by curl. These include deletion, scheduling, polling
and verification overhead; request duration covers a complete response, not time
to first token. It does not calculate a baseline speedup. Compare with a separate
baseline using the same image, model, hardware and cache conditions, and report
initial downloads, donor warmup and snapshot capture separately.

The donor uses the alias `qwen3-0-6b-donor`, so a request for the target model must
be served by the target worker. For ModelExpress, inspect receiving-worker or
capture logs for an actual completed tensor transfer. Plugin initialization and
successful Snapshot restore alone do not prove a P2P transfer. To validate the
combined lifecycle fully, also confirm that a restored target can supply weights
to a fresh peer after the original donor stops.

## Cleanup

Set `enabled: "false"`, commit and push. Argo CD removes the demo Application and
its resources, including its model-cache PVCs. If the storage class reclaims deleted
volumes, downloaded model data is lost. The shared platform Snapshot installation
remains. Disabling is the supported way to free this demo's GPUs under GitOps.

## Sources

- [Snapshot](https://github.com/ai-dynamo/snapshot)
- [ModelExpress Dynamo DGD example](https://github.com/ai-dynamo/modelexpress/blob/main/examples/dynamo_p2p_transfer_k8s/vllm/vllm-multi-node-aggregated.yaml)
- [ModelExpress pause/resume helpers](https://github.com/ai-dynamo/modelexpress/blob/main/modelexpress_client/python/modelexpress/lifecycle.py)
