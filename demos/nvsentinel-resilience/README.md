# NVSentinel health demo

Show a synthetic GPU warning and recovery in the existing Grafana. This demo uses NVSentinel v1.31.0, Kubernetes, and the existing Prometheus.

The demo publishes nonfatal health events with repair action `NONE`. It uses no datastore, model, GPU allocation, quarantine, drain, or reboot controller.

1. Commit and push these files through GitOps. Wait for `nvsentinel` and `demo-nvsentinel-resilience` to become healthy.
2. Open **NVSentinel Health Demo** in Grafana. Select the Prometheus datasource and `node002`.
3. Run the commands below from this directory. Pause between warning and recovery so Grafana can collect each change.

```bash
export DEMO_CONTEXT=kubernetes-admin@asalleh-h200-k8s
./demo.sh fault --context "$DEMO_CONTEXT" --execute
./demo.sh recover --context "$DEMO_CONTEXT" --execute
./demo.sh status --context "$DEMO_CONTEXT"
```

Show the warning counter increase, then the recovery counter increase. The node stays Ready and schedulable. The counters record received health events, not the current fault state. A missing series before its first event is expected. Check the connector scrape panel if metrics stay absent.

GitOps installs the dashboard ConfigMap labelled `grafana_dashboard: "1"`, a publisher ServiceAccount, and two suspended CronJobs. GitOps never triggers a health event. Each manual trigger creates one short-lived Job on `node002`, with no GPU request or volume claim. Jobs expire after one hour. The publisher uses the small `fullstorydev/grpcurl:v1.9.3-alpine` image.

Keep the demo enabled between presentations and repeat the triggers. Omit `--execute` to print a trigger without running it. Set `enabled: "false"` in `config.yaml` to retire the demo through GitOps.

Permanent monitoring settings live in `../../manifests/007-nvsentinel/values.yaml`. Quarantine, draining, remediation, and both datastores remain disabled when the demo is removed.
