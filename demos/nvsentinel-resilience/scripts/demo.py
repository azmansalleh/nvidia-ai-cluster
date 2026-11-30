# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Run one-off health events from the GitOps-managed suspended trigger templates."""

import argparse
import copy
import json
import re
import shlex
import subprocess
import sys
import tomllib
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAMESPACE = "demo-nvsentinel-resilience"
TARGET_NODE = "node002"
DEMO_NODES = ("node002", "node001")
COMPONENT = "demo.nvidia-ai-cluster.io/component"


def command(argv: list, stdin: str | None = None) -> str:
    result = subprocess.run(
        argv, input=stdin, text=True, capture_output=True, timeout=130, check=False
    )
    if result.returncode:
        raise RuntimeError(f"Command failed: {' '.join(argv)}\n{result.stderr.strip()}")
    return result.stdout


def kube(context: str, *args: str, stdin: str | None = None) -> str:
    return command(
        ["kubectl", "--context", context, "--request-timeout=20s", *args], stdin
    )


def get(context: str, *args: str) -> dict:
    return json.loads(kube(context, "get", *args, "-o", "json"))


def node_problems(nodes: list, selected: list, target: str) -> list:
    problems = []
    by_name = {node["metadata"]["name"]: node for node in nodes}
    if set(selected) != set(DEMO_NODES) or target != TARGET_NODE:
        return [
            "Select the two GitOps-configured workers and the configured fault target"
        ]
    for name in selected:
        node = by_name.get(name)
        if not node:
            problems.append(f"Node {name} does not exist")
            continue
        labels = node["metadata"].get("labels", {})
        conditions = node.get("status", {}).get("conditions", [])
        if labels.get("nvidia.com/gpu.present") != "true":
            problems.append(f"{name}: the GPU node label is required")
        if any(
            labels.get(key) == "false"
            for key in (
                "nvsentinel.dgxc.nvidia.com/managed",
                "k8saas.nvidia.com/ManagedByNVSentinel",
            )
        ):
            problems.append(f"{name}: excluded from NVSentinel management")
        if node.get("spec", {}).get("unschedulable"):
            problems.append(f"{name}: already cordoned")
        if not any(
            item["type"] == "Ready" and item["status"] == "True" for item in conditions
        ):
            problems.append(f"{name}: not Ready")
        if any(
            item["status"] == "True"
            and (
                item["type"]
                in {
                    "DiskPressure",
                    "MemoryPressure",
                    "PIDPressure",
                    "NetworkUnavailable",
                }
                or item["type"].startswith(("Gpu", "SysLogs", "DemoGPU"))
            )
            for item in conditions
        ):
            problems.append(f"{name}: an unhealthy condition is already active")
    return problems


def workload_problems(
    pods: list, selected: list, target: str, system_pattern: str
) -> list:
    problems, ready_nodes = [], set()
    for pod in pods:
        metadata, spec, status = (
            pod["metadata"],
            pod.get("spec", {}),
            pod.get("status", {}),
        )
        node, namespace = spec.get("nodeName"), metadata.get("namespace")
        if status.get("phase") in {"Succeeded", "Failed"}:
            continue
        is_demo = namespace == NAMESPACE
        component = metadata.get("labels", {}).get(COMPONENT)
        if (
            is_demo
            and component == "worker"
            and not metadata.get("deletionTimestamp")
            and any(
                item["type"] == "Ready" and item["status"] == "True"
                for item in status.get("conditions", [])
            )
        ):
            ready_nodes.add(node)
        if node != target:
            continue
        if is_demo and component == "worker":
            continue
        if (
            is_demo
            and metadata.get("labels", {}).get("app.kubernetes.io/name")
            == "resilience-publisher"
        ):
            continue
        owners = metadata.get("ownerReferences", [])
        if any(owner.get("kind") == "DaemonSet" for owner in owners):
            continue
        if "kubernetes.io/config.mirror" in metadata.get("annotations", {}):
            continue
        if re.search(system_pattern, namespace or ""):
            continue
        problems.append(
            f"Target has a non-worker Pod subject to draining: {namespace}/{metadata['name']}"
        )
    if not set(selected).issubset(ready_nodes):
        problems.append("A Ready demo worker is required on each selected node")
    return problems


def preflight(context: str, selected: list, target: str) -> None:
    nodes = get(context, "nodes")["items"]
    pods = get(context, "pods", "--all-namespaces")["items"]
    problems = node_problems(nodes, selected, target)
    configs = get(context, "configmaps", "-n", "nvsentinel")["items"]
    parsed = {}
    for config in configs:
        name = config["metadata"]["name"]
        if (
            name == "circuit-breaker"
            and config.get("data", {}).get("status") != "CLOSED"
        ):
            problems.append(
                "NVSentinel circuit breaker is not CLOSED; follow its recovery runbook"
            )
        text = config.get("data", {}).get("config.toml", "")
        labels = config["metadata"].get("labels", {})
        if text and labels.get("app.kubernetes.io/name") in {
            "fault-quarantine",
            "node-drainer",
        }:
            parsed[labels["app.kubernetes.io/name"]] = tomllib.loads(text)
    quarantine = parsed.get("fault-quarantine", {})
    drainer = parsed.get("node-drainer", {})
    expected = json.loads((ROOT / "manifests/quarantine-rule.json").read_text())
    if expected not in quarantine.get("rule-sets", []):
        # Helm adds priority=0 to every rule. Ignore that default for comparison.
        actual = [
            {key: value for key, value in rule.items() if key != "priority"}
            for rule in quarantine.get("rule-sets", [])
        ]
        if expected not in actual:
            problems.append("The reviewed demo quarantine rule is not installed")
    breaker = quarantine.get("circuitBreaker", {})
    if breaker.get("percentage") != 100 or breaker.get("maxNodes", 0) != 0:
        problems.append(
            "This scenario requires the reviewed two-worker breaker settings (100%, maxNodes=0)"
        )
    if (
        breaker.get("maxCordonedNodes", 0) == 1
        or 0 < breaker.get("maxCordonedPercentage", 0) <= 50
    ):
        problems.append(
            "A standing circuit breaker limit blocks the continuity scenario"
        )
    if drainer.get("customDrain", {}).get("enabled"):
        problems.append(
            "Custom drain is enabled; this demo requires review for that drain path"
        )
    if drainer.get("drainGPUPods") is not True:
        problems.append("GPU Pod draining must be enabled")
    policies = drainer.get("userNamespaces", [])
    if not policies or policies[0] != {"name": NAMESPACE, "mode": "Immediate"}:
        problems.append(
            "The first node-drainer namespace policy must select this demo in Immediate mode"
        )
    problems.extend(
        workload_problems(
            pods, selected, target, drainer.get("systemNamespaces", "(?!)")
        )
    )
    deployments = get(context, "deployments", "-n", "nvsentinel")["items"]
    for component in ("fault-quarantine", "node-drainer"):
        matches = [
            item
            for item in deployments
            if item["metadata"].get("labels", {}).get("app.kubernetes.io/name")
            == component
        ]
        if len(matches) != 1 or not matches[0].get("status", {}).get(
            "availableReplicas"
        ):
            problems.append(
                f"{component}: exactly one available Deployment is required"
            )
            continue
        deployment = matches[0]
        status = deployment.get("status", {})
        if status.get("observedGeneration", 0) < deployment["metadata"].get(
            "generation", 1
        ) or status.get("updatedReplicas", 0) != deployment["spec"].get("replicas", 1):
            problems.append(
                f"{component}: wait for the current Deployment rollout to complete"
            )
        args = [
            arg
            for container in matches[0]["spec"]["template"]["spec"]["containers"]
            for arg in container.get("args", [])
        ]
        if "--dry-run=true" in args:
            problems.append(f"{component}: dry run is enabled")
        if (
            component == "fault-quarantine"
            and "--circuit-breaker-enabled=true" not in args
        ):
            problems.append("The fault-quarantine circuit breaker must remain enabled")
    if problems:
        raise RuntimeError(
            "Preflight refused the scenario:\n- " + "\n- ".join(problems)
        )
    print(
        "PASS: selected workers, workload placement, installed policy and breaker checks",
        file=sys.stderr,
    )


def publisher_job(context: str, mode: str, target: str) -> dict:
    cronjob = get(context, "cronjob", f"resilience-{mode}", "-n", NAMESPACE)
    if cronjob["spec"].get("suspend") is not True:
        raise RuntimeError("The GitOps trigger template must remain suspended")
    spec = copy.deepcopy(cronjob["spec"]["jobTemplate"]["spec"])
    pod = spec["template"]["spec"]
    if pod.get("nodeName") != target:
        raise RuntimeError(
            "The requested target differs from the GitOps trigger template"
        )
    publisher = next(
        (
            container
            for container in pod["containers"]
            if container["name"] == "publish"
        ),
        None,
    )
    if publisher is None or publisher.get("command") != [
        "python3",
        "/demo/publish.py",
        mode,
    ]:
        raise RuntimeError(
            "The deployed publisher command differs from the requested action"
        )
    # Copy only the Job spec. Argo CD ownership belongs to the suspended CronJob;
    # these manually requested Jobs are independent and expire after one hour.
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "name": f"resilience-{mode}-{uuid.uuid4().hex[:10]}",
            "namespace": NAMESPACE,
            "labels": {"app.kubernetes.io/name": "resilience-publisher"},
        },
        "spec": spec,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=["preflight", "status", "observe", "fault", "recover"]
    )
    parser.add_argument(
        "--context",
        required=True,
        help="Explicit Kubernetes context; never changes your current context",
    )
    parser.add_argument(
        "--target",
        default=TARGET_NODE,
        help="The fault target configured in GitOps (default: node002)",
    )
    parser.add_argument(
        "--nodes",
        nargs=2,
        default=list(DEMO_NODES),
        help="The two workers configured in GitOps (default: node002 node001)",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Create a one-off Job from the deployed template; default only prints the command",
    )
    args = parser.parse_args()
    if args.action in {"preflight", "status"} and args.execute:
        parser.error("--execute applies only to observe, fault or recover")
    if args.action == "preflight" or (args.action == "fault" and args.execute):
        preflight(args.context, args.nodes, args.target)
        if args.action == "preflight":
            return
    if args.action == "status":
        print(
            kube(args.context, "get", "nodes", "-L", "dgxc.nvidia.com/nvsentinel-state")
        )
        print(kube(args.context, "get", "pods", "-n", NAMESPACE, "-o", "wide"))
        return
    if not args.execute:
        print(
            shlex.join(
                [
                    "kubectl",
                    "--context",
                    args.context,
                    "-n",
                    NAMESPACE,
                    "create",
                    "job",
                    f"resilience-{args.action}-{uuid.uuid4().hex[:10]}",
                    f"--from=cronjob/resilience-{args.action}",
                ]
            )
        )
        return
    job = publisher_job(args.context, args.action, args.target)
    body = json.dumps(job)
    print(kube(args.context, "create", "-f", "-", stdin=body))
    name = job["metadata"]["name"]
    try:
        print(
            kube(
                args.context,
                "wait",
                "-n",
                NAMESPACE,
                f"job/{name}",
                "--for=condition=complete",
                "--timeout=100s",
            )
        )
    except (RuntimeError, subprocess.TimeoutExpired):
        try:
            print(
                kube(
                    args.context,
                    "logs",
                    "-n",
                    NAMESPACE,
                    f"job/{name}",
                    "--all-containers=true",
                    "--tail=20",
                )
            )
        except (RuntimeError, subprocess.TimeoutExpired) as log_error:
            print(f"Could not read publisher logs: {log_error}", file=sys.stderr)
        raise
    print(
        kube(
            args.context,
            "logs",
            "-n",
            NAMESPACE,
            f"job/{name}",
            "--all-containers=true",
            "--tail=20",
        )
    )
    print("The health event was published. Check status to confirm downstream actions.")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(1)
