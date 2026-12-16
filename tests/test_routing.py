"""routing/ の Fluent Bit と Vector が、同じログを同じように振り分けることを確かめる。

Docker を使うので、ROUTING_E2E=1 のときだけ動く。
ROUTING_E2E=1 uv run pytest tests/test_routing.py -v
"""

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("ROUTING_E2E") != "1", reason="ROUTING_E2E=1 のときだけ動く"
)

ROUTING = Path(__file__).parent.parent / "routing"
LOG_FILE = ROUTING / "var" / "log" / "app.log"
LOKI = "http://localhost:3100"
TOOLS = ["fluent-bit", "vector"]


def compose(*args: str) -> None:
    subprocess.run(["docker", "compose", *args], cwd=ROUTING, check=True, capture_output=True)


def generate(service: str) -> None:
    subprocess.run(
        [
            sys.executable,
            str(ROUTING / "generate.py"),
            "--out",
            str(LOG_FILE),
            "--service",
            service,
        ],
        check=True,
    )


def wait_until[T](fetch: Callable[[], T], done: Callable[[T], bool], timeout: float = 90) -> T:
    deadline = time.monotonic() + timeout
    while True:
        try:
            value = fetch()
            if done(value):
                return value
        except OSError:
            pass
        if time.monotonic() > deadline:
            raise TimeoutError(f"{timeout} 秒待っても条件を満たさなかった")
        time.sleep(1)


def loki_lines(tool: str, service: str) -> list[dict[str, Any]]:
    query = urllib.parse.urlencode(
        {
            "query": f'{{tool="{tool}", service="{service}"}}',
            "start": str(time.time_ns() - 3600 * 10**9),
            "limit": "1000",
        }
    )
    with urllib.request.urlopen(f"{LOKI}/loki/api/v1/query_range?{query}") as response:
        result = json.load(response)["data"]["result"]
    return [json.loads(line) for stream in result for _, line in stream["values"]]


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.fixture(scope="module", autouse=True)
def stack() -> Iterator[None]:
    compose("down", "--volumes")
    for path in (ROUTING / "var", ROUTING / "out"):
        shutil.rmtree(path, ignore_errors=True)
    LOG_FILE.parent.mkdir(parents=True)
    for tool in TOOLS:
        (ROUTING / "out" / tool).mkdir(parents=True)
    compose("up", "--detach")
    wait_until(lambda: urllib.request.urlopen(f"{LOKI}/ready").status, lambda s: s == 200)
    generate("orders")
    yield
    compose("down", "--volumes")


@pytest.mark.parametrize("tool", TOOLS)
def test_errors_go_to_errors_file(tool: str):
    path = ROUTING / "out" / tool / "errors.jsonl"
    lines = wait_until(lambda: read_jsonl(path), lambda lines: len(lines) >= 1)

    assert [line["event"] for line in lines] == ["payment_failed"]
    assert "TimeoutError" in lines[0]["exception"]


@pytest.mark.parametrize("tool", TOOLS)
def test_access_logs_go_to_access_file(tool: str):
    path = ROUTING / "out" / tool / "access.jsonl"
    lines = wait_until(lambda: read_jsonl(path), lambda lines: len(lines) >= 1)

    assert [line["event"] for line in lines] == ["request_finished"]
    assert lines[0]["status"] == 200


@pytest.mark.parametrize("tool", TOOLS)
def test_archive_has_all_but_debug_with_email_masked(tool: str):
    lines = wait_until(lambda: loki_lines(tool, "orders"), lambda lines: len(lines) >= 5)

    events = sorted(line["event"] for line in lines)
    assert events == [
        "order_created",
        "payment_failed",
        "request_finished",
        "retrying",
        "user_registered",
    ]
    [registered] = [line for line in lines if line["event"] == "user_registered"]
    assert registered["email"] == "***@example.com"


@pytest.mark.parametrize("tool", TOOLS)
def test_logs_written_while_loki_is_down_arrive_later(tool: str):
    compose("stop", "loki")
    try:
        generate(f"outage-{tool}")
        time.sleep(10)
    finally:
        compose("start", "loki")

    lines = wait_until(lambda: loki_lines(tool, f"outage-{tool}"), lambda lines: len(lines) >= 5)

    assert len(lines) == 5
