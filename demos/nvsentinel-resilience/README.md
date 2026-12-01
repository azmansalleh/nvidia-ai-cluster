# NVSentinel resilience demo

Show NVSentinel cordon and taint `node002`, then recover it. Existing workloads continue. Open the [Grafana dashboard](https://nvai/grafana/d/nvsentinel-resilience-demo/nvsentinel-health-demo).

1. Commit and push these files. Wait for `nvsentinel` and `demo-nvsentinel-resilience` to become healthy in Argo CD.
2. Select `node002`, all error types, and **Last 10 minutes** in Grafana. The **All** node option remains available.
3. Run the quarantine trigger from this directory:

```bash
./demo.sh quarantine --execute
```

NVSentinel reads the health event from MongoDB. It cordons `node002` and applies `demo.nvsentinel.nvidia.com/quarantined=true:NoSchedule`.

Watch **Node schedulable** change from 3 to 2 and **Tainted Nodes** change from 0 to 1. **Node Ready** stays at 3. The timeline shows the quarantine. These three summary cards count the whole cluster. Other node panels follow the Node filter. Running-pod panels exclude publisher Jobs.

4. After the quarantine appears, run recovery:

```bash
./demo.sh recover --execute
```

Recovery publishes a matching healthy report first. NVSentinel removes its demo taint and uncordons the node. The command also recovers all six monitoring checks. Node panels update after the next kube-state-metrics scrape. Wait for **Node schedulable = 3** and **Tainted Nodes = 0** before another quarantine.

Fault-quarantine handles node changes. Drain and repair controllers remain disabled. All reports request that NVSentinel skip draining. The publisher tolerates the cordon and demo taint so recovery can run.

The rule matches only the demo agent, `DemoNodeQuarantine`, and `node002`. It replaces the built-in rules. Review `../../manifests/007-nvsentinel/rules-values.yaml` before adapting it.

The script defaults to context `kubernetes-admin@asalleh-h200-k8s`. Set `DEMO_CONTEXT` or pass `--context` to override it.

Use `burst` for 33 occurrences and 33 recoveries across six error types. Use `fault` for one occurrence per type. These checks use `STORE_ONLY` and do not quarantine nodes. Use `logs` or `status` to inspect the demo. Omit `--execute` to preview.

Counts cover the selected time range; graphs use a rolling window of that duration. Recovery does not subtract occurrences. Old reports age out. Earlier peaks remain in history. New metric series need two scrapes.

GitOps installs four suspended CronJobs, the publisher configuration, and the dashboard. It does not trigger faults. Jobs expire after one hour. Keep the demo enabled between presentations.
