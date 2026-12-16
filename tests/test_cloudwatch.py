"""routing/ で Fluent Bit と Vector に任せた「振り分け」と「伏せ字」を、
CloudWatch Logs でも確かめる。

本物の AWS ではなく、手元で動く AWS Emulator を相手にする。
エミュレーターを起動し、routing/aws-emulator-env.sh で接続先を切り替えてから動かす。
CLOUDWATCH_E2E=1 のときだけ動く。

. routing/aws-emulator-env.sh && CLOUDWATCH_E2E=1 uv run pytest tests/test_cloudwatch.py -v
"""

import json
import os
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("CLOUDWATCH_E2E") != "1", reason="CLOUDWATCH_E2E=1 のときだけ動く"
)

ROUTING = Path(__file__).parent.parent / "routing"
EMAIL = "taro.yamada@example.com"

# CloudWatch Logs のデータ保護ポリシー。
# メールアドレスを見つけたら数えて（Audit）、伏せる（Deidentify）。
DATA_PROTECTION_POLICY = {
    "Name": "mask-email",
    "Version": "2021-06-01",
    "Statement": [
        {
            "Sid": "audit",
            "DataIdentifier": ["arn:aws:dataprotection::aws:data-identifier/EmailAddress"],
            "Operation": {"Audit": {"FindingsDestination": {}}},
        },
        {
            "Sid": "redact",
            "DataIdentifier": ["arn:aws:dataprotection::aws:data-identifier/EmailAddress"],
            "Operation": {"Deidentify": {"MaskConfig": {}}},
        },
    ],
}

# CloudWatch pipelines の設定。mask.lua と同じく、メールアドレスの @ より前を *** に置き換える。
PIPELINE = """
pipeline:
  source:
    cloudwatch_logs:
      log_group_names: ["/app/orders"]
  processor:
    - parse_json: {}
    - substitute_string:
        entries:
          - source: email
            from: "^[^@]+"
            to: "***"
  sink:
    - cloudwatch_logs:
        log_group: "/app/archive"
"""


@pytest.fixture(scope="module")
def boto3() -> Any:
    return pytest.importorskip("boto3")


@pytest.fixture(scope="module")
def logs(boto3: Any) -> Any:
    return boto3.client("logs")


@pytest.fixture(scope="module")
def lines(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    """routing の検証と同じ6行のログ（structlog が書いた JSON）。"""
    out = tmp_path_factory.mktemp("log") / "app.log"
    subprocess.run([sys.executable, str(ROUTING / "generate.py"), "--out", str(out)], check=True)
    return out.read_text(encoding="utf-8").splitlines()


@pytest.fixture
def group(logs: Any) -> Iterator[str]:
    """テストごとに別名のロググループとログストリーム（s）を作る。"""
    name = f"/app/orders-{uuid.uuid4().hex[:8]}"
    logs.create_log_group(logGroupName=name)
    logs.create_log_stream(logGroupName=name, logStreamName="s")
    yield name
    logs.delete_log_group(logGroupName=name)


def put(logs: Any, group: str, messages: list[str]) -> None:
    now = int(time.time() * 1000)
    events = [{"timestamp": now + i, "message": m} for i, m in enumerate(messages)]
    logs.put_log_events(logGroupName=group, logStreamName="s", logEvents=events)


def read(logs: Any, group: str, **kwargs: Any) -> list[dict[str, Any]]:
    events = logs.get_log_events(
        logGroupName=group, logStreamName="s", startFromHead=True, **kwargs
    )["events"]
    return [json.loads(e["message"]) for e in events]


def insights(logs: Any, group: str, query: str) -> list[dict[str, str]]:
    now = int(time.time())
    query_id = logs.start_query(
        logGroupName=group, startTime=now - 600, endTime=now + 60, queryString=query
    )["queryId"]
    for _ in range(50):
        result = logs.get_query_results(queryId=query_id)
        if result["status"] == "Complete":
            return [
                {f["field"]: f["value"] for f in row if not f["field"].startswith("@")}
                for row in result["results"]
            ]
        time.sleep(0.2)
    raise TimeoutError("Logs Insights の結果が返らない")


def test_level_filter_picks_errors(logs: Any, group: str, lines: list[str]) -> None:
    """routing の errors.jsonl と同じものを、JSON の条件で取り出せる。"""
    put(logs, group, lines)
    events = logs.filter_log_events(logGroupName=group, filterPattern='{ $.level = "error" }')
    picked = [json.loads(e["message"]) for e in events["events"]]
    assert [e["event"] for e in picked] == ["payment_failed"]
    assert "TimeoutError" in picked[0]["exception"]


def test_insights_counts_by_level(logs: Any, group: str, lines: list[str]) -> None:
    """Logs Insights で、JSON の項目（level）ごとに数えられる。"""
    put(logs, group, lines)
    rows = insights(logs, group, "stats count(*) as n by level | sort level")
    assert rows == [
        {"level": "debug", "n": "1"},
        {"level": "error", "n": "1"},
        {"level": "info", "n": "3"},
        {"level": "warning", "n": "1"},
    ]


def test_metric_filter_counts_errors(logs: Any, lines: list[str]) -> None:
    """error のログを数えるメトリクスフィルターが、6行のうち1行に合う。"""
    matches = logs.test_metric_filter(filterPattern='{ $.level = "error" }', logEventMessages=lines)
    assert [m["eventNumber"] for m in matches["matches"]] == [6]


def test_data_protection_masks_on_read(logs: Any, group: str, lines: list[str]) -> None:
    """データ保護ポリシーは、保存したログを読み出すときに伏せる。"""
    user = next(line for line in lines if "user_registered" in line)

    put(logs, group, [user])  # ポリシーを付ける前に入れたログ
    logs.put_data_protection_policy(
        logGroupIdentifier=group, policyDocument=json.dumps(DATA_PROTECTION_POLICY)
    )
    put(logs, group, [user])  # ポリシーを付けたあとに入れたログ

    before, after = read(logs, group)
    assert before["email"] == EMAIL, "ポリシーを付ける前に入れたログは伏せられない"
    assert after["email"] == "*" * len(EMAIL), "付けたあとに入れたログは、全体が * になる"
    assert after["user_id"] == 7, "メールアドレス以外はそのまま"

    # logs:Unmask の権限があれば、元の値を読める（＝元の値は保存されている）。
    assert [e["email"] for e in read(logs, group, unmask=True)] == [EMAIL, EMAIL]

    # Logs Insights の結果も伏せられる。
    rows = insights(logs, group, 'fields email | filter event = "user_registered"')
    assert sorted(r["email"] for r in rows) == sorted([EMAIL, "*" * len(EMAIL)])

    status = logs.describe_log_groups(logGroupNamePrefix=group)["logGroups"][0]
    assert status["dataProtectionStatus"] == "ACTIVATED"


def test_pipeline_masks_like_mask_lua(boto3: Any, lines: list[str]) -> None:
    """CloudWatch pipelines の substitute_string で、mask.lua と同じ伏せ字にできる。"""
    pipelines = boto3.client("observabilityadmin")
    records = [{"Data": line, "Type": "STRING"} for line in lines]
    results = pipelines.test_telemetry_pipeline(Configuration={"Body": PIPELINE}, Records=records)
    out = [json.loads(r["Record"]["Data"]) for r in results["Results"]]
    user = next(e for e in out if e["event"] == "user_registered")
    assert user["email"] == "***@example.com"
    assert [e["event"] for e in out] == [json.loads(line)["event"] for line in lines]
