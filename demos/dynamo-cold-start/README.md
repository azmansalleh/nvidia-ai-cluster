# Dynamo cold-start demo

Serve Qwen3-0.6B with a ModelExpress donor on `node002` and a Snapshot-enabled vLLM
worker on `node001`, behind one Dynamo frontend. All resources are in `manifests/`.

| File | Purpose |
| --- | --- |
| `manifests/deploy.yaml` | DynamoGraphDeployment: frontend, ModelExpress source and Snapshot-enabled target |
| `manifests/coordinator.yaml` | ModelExpress server and Redis discovery |
| `manifests/cache.yaml` | Two node-local model-cache PVCs and model-download Jobs |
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
  installed Snapshot operator and healthy agents on both nodes.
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

The donor uses the alias `cold-start-donor`, so a request for the target model must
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
