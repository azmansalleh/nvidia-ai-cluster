# Before You Upgrade

This bundle was generated for the `argocd` deployer. The steps below apply only
when this bundle is applied over an existing installation of an earlier version.
A fresh install can skip this file.

Each entry covers only the boundary this bundle's pinned version lands in. To
check your exact move, including any earlier boundary you would cross, run
`aicr upgrade-check` against the recipe you deployed from.

## nodewright-operator: manual

This bundle pins `v0.21.0`. Applies when upgrading from `<0.18.0` into `>=0.18.0 <=0.21.0`.

v0.18.0 renames skyhook.nvidia.com/v1alpha1 Skyhook to nodewright.nvidia.com/v1alpha1 NodeWright, moves DeploymentPolicy to the same group, and shifts the on-node annotation, label and finalizer prefix. An operator-side mirror migrates the objects for you, but completion status is then written only on the new kind and the attempt to mirror it back to the legacy object fails in a reconcile conflict loop, so Skyhook.status stays empty forever on a cluster where tuning has genuinely finished. Anything still reading the legacy status waits on a value that never arrives. The legacy object also goes read-only: the post-rename admission webhook rejects any spec, pause or disable change to it, so the first attempt to alter tuning after the upgrade fails rather than the cluster merely reporting the wrong status. Deletions and identical re-applies are still accepted, which is why a steady-state sync keeps working and the break only surfaces on a real edit.

**Before you start:** Every Skyhook is complete with no nodes in progress. Upstream makes this a requirement rather than a recommendation: the migration relabels the operator's package and per-node ConfigMaps so the post-rename operator adopts them instead of recreating them, and that flow assumes no in-flight package work to disrupt. Check with `kubectl get skyhooks.skyhook.nvidia.com -o custom-columns=NAME:.metadata.name,STATUS:.status.status,INPROGRESS:.status.nodesInProgress` and proceed only when nothing is actively rolling out. paused and disabled objects are fine to leave as they are — the mirror carries that state onto the NodeWright — but do not unpause or enable one until its pre-upgrade package pods are gone.

**Reversible:** no.

**Steps for argocd:**

1. `expect-operator-downtime-during-the-hook`: The chart runs a selector-migration pre-upgrade hook that DELETES the operator Deployment before it is recreated, because spec.selector is immutable and the rename changes it. If that hook fails, the sync can stop with the Deployment already gone and no operator running. Re-sync to recover.\
   *Why:* Verified on the helm path, where a hook Job that tripped its deadline left the namespace with zero operator pods and the release in `failed`. The deletion itself is correct: it avoids a release wedged on "Pending termination" when the running operator predates label-based webhook discovery. The hook ships in the chart rather than the deployer, so any path that runs the chart's hooks carries the same gap between delete and recreate; the failure was not reproduced on argocd, flux, or fleet specifically.
2. `upgrade-operator`: Bump the operator's chart version in its own Application, HelmRelease, or Fleet bundle and sync it, before touching any CR.\
   *Why:* The chart ships both groups' CRDs and RBAC, and the mirror imports each Skyhook into a NodeWright. Per-node state is copied to the nodewright.nvidia.com/* prefix, so packages are not re-run. The new objects are outside the reconciler's inventory at this point, so it neither prunes nor flags them.
3. `rename-crs-in-one-commit`: In a single git commit, remove each Skyhook manifest and add the NodeWright equivalent: apiVersion skyhook.nvidia.com/v1alpha1 becomes nodewright.nvidia.com/v1alpha1, kind Skyhook becomes NodeWright, metadata.name is unchanged. DeploymentPolicy changes apiVersion only. Then sync or reconcile.\
   *Why:* The reconciler adopts the mirror-created NodeWright and prunes the Skyhook in one pass. Leaving both in git opens a window where the mirror and the reconciler both write the NodeWright and a stale Skyhook re-import stomps the git edit; do not reach for kubectl here, since anything applied by hand is reverted on the next reconcile. Rewrite apiVersion and kind only: a blanket substitution also rewrites nodeSelectors and podNonInterruptLabels, which name your labels rather than the operator's, and pointing them at keys nothing carries makes the CR match no node.
4. `verify-migration`: kubectl get nodewrights.nodewright.nvidia.com lists a NodeWright for each former Skyhook, node annotations are present under the nodewright.nvidia.com/ prefix, and no package re-ran.\
   *Why:* Confirms the mirror adopted live lifecycle position rather than handing the new object a fresh rollout.

**References:**

- https://github.com/NVIDIA/nodewright/blob/main/docs/getting-started/migration.md
- https://github.com/NVIDIA/nodewright/blob/main/docs/getting-started/migration.md#prerequisite-all-skyhooks-must-be-complete
- https://github.com/NVIDIA/aicr/blob/main/docs/user/component-catalog.md#nodewright-operator-v0180-renames-skyhook-to-nodewright
- https://github.com/NVIDIA/aicr/issues/2593
- https://github.com/NVIDIA/aicr/issues/2594

## kai-scheduler: manual

This bundle pins `v0.17.1`. Applies when upgrading from `>=0.16.9 <0.17.1` into `=0.17.1`.

0.17.1 replaces the global.fips boolean with global.fipsMode (on/off). The 0.17.0 chart also removes the admission.certSecretName and queuecontroller.certSecretName values; the operator uses fixed TLS secret names. Existing values must be reconciled with these chart changes.

**Before you start:** This guidance covers the AICR 0.16.9 baseline and 0.17.0, assessed against the 0.17.0 and 0.17.1 release changes. Earlier sources are not assessed.

**Steps for argocd:**

1. `migrate-values`: Export the installed values and custom resources. If global.fips is set, replace it with global.fipsMode set to the quoted string "on" or "off". Remove admission.certSecretName and queuecontroller.certSecretName overrides; check that certificate provisioning uses kai-admission-webhook-tls-secret and queue-webhook-tls-secret.\
   *Why:* Keeping removed keys does not configure the new chart and can silently lose the intended FIPS or certificate configuration.
2. `reconcile-and-verify`: Apply the generated bundle through the selected deployer, then verify webhook readiness and scheduling of representative queued and gang workloads before resuming normal submissions.\
   *Why:* Controller readiness alone does not verify existing queue and workload configuration across the chart migration.

**References:**

- https://github.com/kai-scheduler/KAI-Scheduler/releases/tag/v0.17.0
- https://github.com/kai-scheduler/KAI-Scheduler/releases/tag/v0.17.1

## nvsentinel: v1.31.0 to v1.34.0

**AICR upgrade assessment: blocked.** AICR 1.3.0 has transition records only through NVSentinel v1.31.0. Its upgrade check does not approve this version change. Obtain an upstream assessment before rollout. A successful bundle build or Helm render does not establish upgrade safety. Strict Helm lint also flags the published chart version format, `v1.34.0`, as it did for `v1.31.0`.

This configuration adds a fresh Percona datastore because no NVSentinel datastore is deployed. It does not migrate an existing database. AICR bundles `psmdb-operator`, `nvsentinel-mongodb` and its client-certificate and connection resources separately. The NVSentinel chart's embedded MongoDB stays disabled.

The three MongoDB members use `local-path` volumes of 8 GiB each. They select the control-plane node to keep the GPU workers available. All three members share that node, so this placement does not protect against its failure. The control-plane node needs at least 3 CPU cores and 4.5 GiB available for MongoDB resource requests.

1. Resolve the AICR upgrade assessment before publishing this candidate to the reconciled branch.
2. Verify the control-plane label, available resources, `local-path` storage and the absence of another Percona operator.
3. Review the v1.32.0, v1.33.0 and v1.34.0 release notes. Verify the DCGM version before rollout.
4. Complete demo recovery before the upgrade. Keep `007-nvsentinel/rules-values.yaml` after the base values in the NVSentinel Application.
5. Wait for the Percona operator, replica set, client certificate and NVSentinel controllers to become healthy before triggering a fault.

Argo CD renders the new chart defaults with the supplied values. The new NVIDIA workloads are `nvidia-metadata-collector`, `pod-device-mapper` and `nvidia-labeler`. The previous `metadata-collector` DaemonSet is removed. Reboot/reset remediation stays disabled.

The bundle build has no live snapshot evidence to exclude another Percona operator. That check remains necessary before deployment.

**References:**

- [NVSentinel v1.32.0](https://github.com/NVIDIA/NVSentinel/releases/tag/v1.32.0)
- [NVSentinel v1.33.0](https://github.com/NVIDIA/NVSentinel/releases/tag/v1.33.0)
- [NVSentinel v1.34.0](https://github.com/NVIDIA/NVSentinel/releases/tag/v1.34.0)
- [AICR quarantine mixin](https://github.com/NVIDIA/aicr/blob/v1.3.0/recipes/mixins/nvsentinel-quarantine.yaml)

## Dynamo 1.4.2 to 1.5.0 migration prerequisites

When upgrading from 1.4.2, apply these prerequisites as well as the 1.6.2 guidance above.

1.5.0 migrates CRD storage to v1beta1, removes v1alpha1 admission endpoints and DynamoCheckpoint, and moves checkpointing to the standalone Snapshot operator. Bundled NATS is disabled by default; accepting that default removes NATS and rolls managed workloads without NATS_SERVER.

**Before you start:** This guidance starts at the AICR 1.4.2 baseline. Earlier sources are outside the assessed migration range.

**Steps for argocd:**

1. `preserve-event-plane`: Export release values and Dynamo custom resources. Check for DYN_EVENT_PLANE=nats, DYN_REQUEST_PLANE=nats and NATS request tracing. If these are in use, explicitly retain global.nats.install or configure an external server through dynamo-operator.natsAddr before applying the new bundle.\
   *Why:* The new NATS default can remove a dependency of existing workloads.
2. `migrate-checkpointing`: If checkpointing is used, install the standalone Snapshot operator and its CRDs first, enable checkpoint.enabled, and migrate saved DynamoCheckpoint definitions to PodSnapshot before removing old resources. Update checkpointRef references to PodSnapshot.\
   *Why:* The Dynamo operator no longer reconciles DynamoCheckpoint.
3. `migrate-epp`: If using the Go endpoint picker, migrate its deployment and configuration to the Rust endpoint picker before upgrading.\
   *Why:* 1.5.0 removes the Go EPP implementation.
4. `reconcile-api-and-runtime`: Update externally managed admission webhook paths and apiVersions to v1beta1. Apply the bundle with its CRDs and let the built-in storage migrator convert existing objects. Verify storedVersions, webhook readiness and reconciliation of existing deployments. Supply a main-component image; for non-semver image tags or digests, set runtimeVersionOverride to the actual runtime version.\
   *Why:* Removed admission endpoints break requests, and runtime feature defaults depend on the workload image rather than operator version.

**References:**

- https://github.com/ai-dynamo/dynamo/releases/tag/v1.5.0
- https://github.com/ai-dynamo/dynamo/blob/v1.5.0/deploy/helm/charts/platform/README.md
