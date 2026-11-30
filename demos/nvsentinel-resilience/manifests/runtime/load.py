# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Bounded inference traffic and Prometheus metrics using the Python standard library."""

import json
import logging
import os
import signal
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BUCKETS = (0.25, 0.5, 1, 2, 5, 10, 20, 30, 60)
STOP = threading.Event()
LOCK = threading.Lock()
LOGGER = logging.getLogger(__name__)
COUNTS = {"success": 0, "error": 0}
LATENCIES = [0] * len(BUCKETS)
TOTAL_SECONDS = 0.0
TOKENS = 0


def record(success: bool, seconds: float, tokens: int) -> None:
    global TOTAL_SECONDS, TOKENS
    with LOCK:
        COUNTS["success" if success else "error"] += 1
        TOTAL_SECONDS += seconds
        TOKENS += tokens
        for index, bound in enumerate(BUCKETS):
            LATENCIES[index] += int(seconds <= bound)


def metrics() -> bytes:
    with LOCK:
        count = sum(COUNTS.values())
        lines = ["# TYPE demo_inference_requests_total counter"]
        lines.extend(
            f'demo_inference_requests_total{{outcome="{outcome}"}} {value}'
            for outcome, value in COUNTS.items()
        )
        lines.append("# TYPE demo_inference_request_duration_seconds histogram")
        lines.extend(
            f'demo_inference_request_duration_seconds_bucket{{le="{bound}"}} {value}'
            for bound, value in zip(BUCKETS, LATENCIES)
        )
        lines.extend(
            [
                f'demo_inference_request_duration_seconds_bucket{{le="+Inf"}} {count}',
                f"demo_inference_request_duration_seconds_count {count}",
                f"demo_inference_request_duration_seconds_sum {TOTAL_SECONDS}",
                "# TYPE demo_inference_completion_tokens_total counter",
                f"demo_inference_completion_tokens_total {TOKENS}",
            ]
        )
    return ("\n".join(lines) + "\n").encode()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path not in {"/metrics", "/healthz"}:
            self.send_error(404)
            return
        body = metrics() if self.path == "/metrics" else b"ok\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


def generate() -> None:
    endpoint = os.environ["INFERENCE_URL"]
    model = os.environ["MODEL"]
    sequence = 0
    while not STOP.is_set():
        sequence += 1
        payload = json.dumps(
            {
                "model": model,
                "messages": [
                    {
                        "role": "user",
                        "content": f"Request {sequence}: explain GPU health in one sentence.",
                    }
                ],
                "max_tokens": 128,
                "temperature": 0,
                "stream": False,
            }
        ).encode()
        request = urllib.request.Request(
            endpoint,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        started = time.monotonic()
        success, tokens = False, 0
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                result = json.loads(response.read(1024 * 1024))
            choices = result.get("choices") or []
            success = bool(choices and not result.get("error"))
            tokens = (
                max(0, int(result.get("usage", {}).get("completion_tokens", 0)))
                if success
                else 0
            )
        except urllib.error.HTTPError as error:
            error.close()
            LOGGER.warning("Inference HTTP error: %s", error.code)
        except (
            urllib.error.URLError,
            TimeoutError,
            OSError,
            ValueError,
            TypeError,
        ) as error:
            LOGGER.warning("Inference failed: %s", type(error).__name__)
        seconds = time.monotonic() - started
        record(success, seconds, tokens)
        LOGGER.info(
            json.dumps({"success": success, "duration_seconds": round(seconds, 3)})
        )
        STOP.wait(2)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: STOP.set())
    server = ThreadingHTTPServer(("0.0.0.0", 9091), Handler)
    server.timeout = 1
    workers = [threading.Thread(target=generate, daemon=True) for _ in range(2)]
    for worker in workers:
        worker.start()
    try:
        while not STOP.is_set():
            server.handle_request()
    finally:
        server.server_close()
        for worker in workers:
            worker.join(timeout=32)


if __name__ == "__main__":
    main()
