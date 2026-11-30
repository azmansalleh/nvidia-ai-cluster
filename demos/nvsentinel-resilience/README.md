# NVSentinel resilience demo

Deploy the demo once with GitOps. Trigger a synthetic GPU fault during each presentation, watch NVSentinel quarantine and drain the node, then trigger recovery. Keep the workloads and dashboard deployed between presentations.

## 1. Deploy with GitOps

1. Stop the old demo if it occupies these workers. This demo uses one GPU on `node001` and one on `node002`.
2. Set `enabled: "true"` in this demo's `config.yaml`. Commit and push through the normal GitOps workflow.
3. Complete the NVSentinel upgrade prerequisites in the root `manifests/UPGRADING.md`. Wait for the datastore, NVSentinel and demo applications to become healthy.
4. Open **NVSentinel Resilience Demo** in the existing Grafana instance. Select the Prometheus datasource and the two demo nodes. Confirm successful requests before triggering a fault.

GitOps manages:

- Two inference workers, the frontend and continuous request traffic.
- The dashboard ConfigMap labelled `grafana_dashboard: "1"` and the traffic ServiceMonitor.
- Suspended `resilience-fault`, `resilience-recover` and `resilience-observe` CronJobs, used only as manual trigger templates.
- NVSentinel settings and policies in `manifests/007-nvsentinel/values.yaml` and `manifests/007-nvsentinel/rules-values.yaml` at the repository root. Both files remain active when the demo is disabled.
- The Percona MongoDB datastore, managed by AICR-generated applications, with persistent volumes on `local-path`.

The workload, dashboard and trigger templates stay in `demo-nvsentinel-resilience`. Grafana and Prometheus discovery must include this namespace. Monitor labels use `release: kube-prometheus-stack`.

The fault target is `node002`. Placement and quarantine rules use the node names directly, so no manual node labels are required. The breaker stays enabled at 100% for this two-worker scenario. Enabling quarantine and draining also enables the existing rules for genuine faults in the shared cluster.

## 2. Trigger during the demo

Run from this directory with Python 3.11 or later. Set the intended context:

```bash
export DEMO_CONTEXT=your-reviewed-context
```

Show the baseline: two Ready inference workers, successful requests and steady latency. Trigger the fault:

```bash
./demo.sh fault --context "$DEMO_CONTEXT" --execute
./demo.sh status --context "$DEMO_CONTEXT"
```

The command checks readiness, existing faults, workload placement and the installed NVSentinel policy before creating a one-off Job. GitOps sync never publishes a fault. Omitting `--execute` only prints the trigger command.

In Grafana, show the health event, quarantine, worker eviction and request outcomes. Kubernetes Ready can remain true while the node is cordoned. The surviving worker serves requests; interrupted requests can fail.

After the target worker is evicted, trigger recovery:

```bash
./demo.sh recover --context "$DEMO_CONTEXT" --execute
./demo.sh status --context "$DEMO_CONTEXT"
```

Wait for both workers to become Ready. Required anti-affinity keeps one worker per node. The replacement waits during quarantine and starts on `node002` after recovery, restoring the baseline for the next presentation. Model download and startup affect this wait.

Leave `enabled: "true"` between presentations. Each trigger creates a fresh Job; completed trigger Jobs expire after one hour. You can also run `./demo.sh observe --context "$DEMO_CONTEXT" --execute` to show `STORE_ONLY` observation without quarantine.

The fault is synthetic and requests repair action `NONE`. It exercises real quarantine and eviction without requesting a reboot or GPU reset. If publication times out, inspect the Job logs and node state before another attempt. Other active faults or a tripped breaker can prevent recovery.

To retire the demo, complete recovery before disabling it in GitOps. Removing the demo namespace does not uncordon nodes. NVSentinel keeps its settings in the shared values files.
