# NVSentinel health demo

Show synthetic GPU, memory, thermal, NVLink, NIC, and PCIe warnings in [Grafana](https://nvai/grafana/d/nvsentinel-resilience-demo/nvsentinel-health-demo?var-node=node002). All reports are nonfatal and use repair action `NONE` and processing strategy `STORE_ONLY`. The demo uses the existing NVSentinel and Prometheus.

1. Commit and push the files through GitOps. Wait for `nvsentinel` and `demo-nvsentinel-resilience` to become healthy.
2. Open **NVSentinel Health Demo**. Select the Prometheus datasource, `node002`, and all checks.
3. Run the burst from this directory. Watch the warning rates, check distribution, and recovery counters change for approximately two minutes.

```bash
export DEMO_CONTEXT=kubernetes-admin@asalleh-h200-k8s
./demo.sh burst --context "$DEMO_CONTEXT" --execute
```

The burst publishes 33 warnings and 12 recoveries across six check types. Uneven pauses create distinct waves. The final wave reports recovery for every check. The node stays Ready and schedulable.

Use `fault` to send one warning per check. Use `recover` to send one recovery per check. Use `logs` to read the publisher output, or `status` to inspect the demo. Omit `--execute` to preview a trigger.

The counters record received health events since the connector starts. They do not show the current fault state. The rate charts need two scrapes before a new series appears. Missing series before the first report are expected.

GitOps installs the dashboard, publisher configuration, ServiceAccount, and three suspended CronJobs. Each trigger creates one Job on `node002`. Jobs expire after one hour. The demo requests no GPUs, persistent volumes, additional services, or datastore. Logs remain in the publisher pods.

Keep the demo enabled and repeat the triggers between presentations. Set `enabled: "false"` in `config.yaml` to remove it through GitOps. Permanent monitoring settings remain in `../../manifests/007-nvsentinel/values.yaml`.
