# NVSentinel resilience demo

Show NVSentinel cordon and taint `node002`, then recover it. Existing workloads continue. Open the [Grafana dashboard](https://nvai/grafana/d/nvsentinel-resilience-demo/nvsentinel-health-demo).

1. Commit and push these files. Wait for `nvsentinel` and `demo-nvsentinel-resilience` to become healthy in Argo CD.
2. Select `node002`, all error types, and **Last 10 minutes** in Grafana. The **All** node option remains available.
3. Run the quarantine trigger from this directory:

```bash
export DEMO_CONTEXT=kubernetes-admin@asalleh-h200-k8s
./demo.sh quarantine --context "$DEMO_CONTEXT" --execute
```

NVSentinel reads the health event from MongoDB. It cordons `node002` and applies `demo.nvsentinel.nvidia.com/quarantined=true:NoSchedule`.

Watch **Node schedulable** become **Cordoned**, **Demo NoSchedule taint** become **Applied**, and the quarantine timeline change color. **Node Ready** stays Ready. Running-pod panels exclude publisher Jobs.

4. After the quarantine appears, run recovery:

```bash
./demo.sh recover --context "$DEMO_CONTEXT" --execute
```

Recovery publishes a matching healthy report first. NVSentinel removes its demo taint and uncordons the node. The command also recovers all six monitoring checks. Node panels update after the next kube-state-metrics scrape. Wait for **Schedulable** and **Clear** before another quarantine.

Fault-quarantine handles node changes. Drain and repair controllers remain disabled. All reports request that NVSentinel skip draining. The publisher tolerates the cordon and demo taint so recovery can run.

The rule matches only the demo agent, `DemoNodeQuarantine`, and `node002`. It replaces the built-in rules. Review `../../manifests/007-nvsentinel/rules-values.yaml` before adapting it.

Use `burst` for 33 occurrences and 33 recoveries across six error types. Use `fault` for one occurrence per type. These checks use `STORE_ONLY` and do not quarantine nodes. Use `logs` or `status` to inspect the demo. Omit `--execute` to preview.

Counts cover the selected time range; graphs use a rolling window of that duration. Recovery does not subtract occurrences. Old reports age out. Earlier peaks remain in history. New metric series need two scrapes.

GitOps installs four suspended CronJobs, the publisher configuration, and the dashboard. It does not trigger faults. Jobs expire after one hour. Keep the demo enabled between presentations.
