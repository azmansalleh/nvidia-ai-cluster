# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Publish a fixed demo event through the node-local platform connector."""

import json
import os
import sys
import uuid
from pathlib import Path

AGENT = "nvsentinel-resilience-demo"
FAULT_CHECK = "DemoGPUFault"


def event_fields(mode: str, node: str) -> dict:
    """Keep every demo event outside physical remediation, including recovery."""
    if mode not in {"observe", "fault", "recover"} or not node:
        raise ValueError("A supported mode and an explicit node are required")
    return {
        "version": 1,
        "agent": AGENT,
        "componentClass": "GPU",
        "checkName": "DemoGPUObservation" if mode == "observe" else FAULT_CHECK,
        "isFatal": True,
        "isHealthy": mode == "recover",
        "message": f"Synthetic resilience demo: {mode}; no hardware repair requested",
        "recommendedAction": 0,  # datamodels.RecommendedAction.NONE
        "nodeName": node,
        "processingStrategy": 2 if mode == "observe" else 1,
        "id": str(uuid.uuid4()),
    }


def message_types() -> tuple:
    """Describe only the public wire fields this client sends; no code generation."""
    from google.protobuf import (
        descriptor_pb2,
        descriptor_pool,
        message_factory,
        timestamp_pb2,
    )

    schema = descriptor_pb2.FileDescriptorProto(
        name="resilience_demo.proto", package="datamodels", syntax="proto3"
    )
    schema.dependency.append("google/protobuf/timestamp.proto")
    event = schema.message_type.add(name="HealthEvent")
    # Field numbers match data-models/protobufs/health_event.proto.
    # Enum values use int32 here; their protobuf wire encoding is identical.
    for name, number, kind in [
        ("version", 1, 13),
        ("agent", 2, 9),
        ("componentClass", 3, 9),
        ("checkName", 4, 9),
        ("isFatal", 5, 8),
        ("isHealthy", 6, 8),
        ("message", 7, 9),
        ("recommendedAction", 8, 5),
        ("nodeName", 13, 9),
        ("processingStrategy", 16, 5),
        ("id", 17, 9),
    ]:
        event.field.add(name=name, number=number, type=kind, label=1)
    event.field.add(
        name="generatedTimestamp",
        number=12,
        type=11,
        label=1,
        type_name=".google.protobuf.Timestamp",
    )
    batch = schema.message_type.add(name="HealthEvents")
    batch.field.add(name="version", number=1, type=13, label=1)
    batch.field.add(
        name="events", number=2, type=11, label=3, type_name=".datamodels.HealthEvent"
    )
    pool = descriptor_pool.DescriptorPool()
    pool.AddSerializedFile(timestamp_pb2.DESCRIPTOR.serialized_pb)
    pool.Add(schema)
    return tuple(
        message_factory.GetMessageClass(
            pool.FindMessageTypeByName(f"datamodels.{name}")
        )
        for name in ("HealthEvent", "HealthEvents")
    )


def main() -> None:
    import grpc

    mode = sys.argv[1]
    node = os.environ["NODE_NAME"]
    fields = event_fields(mode, node)
    event_type, batch_type = message_types()
    event = event_type(**fields)
    event.generatedTimestamp.GetCurrentTime()
    batch = batch_type(version=1, events=[event])
    # The projected token stays in the container. Never print it or pass it in argv.
    token = Path("/var/run/demo-token/token").read_text().strip()
    if not token:
        raise ValueError("The projected publisher token is empty")
    with grpc.insecure_channel("unix:///var/run/nvsentinel/nvsentinel.sock") as channel:
        send = channel.unary_unary(
            "/datamodels.PlatformConnector/HealthEventOccurredV1",
            request_serializer=lambda value: value.SerializeToString(),
            response_deserializer=lambda value: value,
        )
        send(
            batch,
            timeout=30,
            metadata=(
                ("authorization", f"Bearer {token}"),
                ("idempotency-key", fields["id"]),
            ),
        )
    print(
        json.dumps({"published": mode, "node": node, "event_id": fields["id"]}),
        flush=True,
    )


if __name__ == "__main__":
    main()
