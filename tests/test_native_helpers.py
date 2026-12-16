"""ライブラリごとに用意されている、テストでログを確かめる方法。"""

import logging

import pytest
import structlog
from loguru import logger


def test_stdlib_with_pytest_caplog(caplog: pytest.LogCaptureFixture):
    log = logging.getLogger("app")

    with caplog.at_level(logging.INFO):
        log.info("order_created", extra={"order_id": 42})

    [record] = caplog.records
    assert record.getMessage() == "order_created"
    assert record.order_id == 42


def test_structlog_with_capture_logs():
    with structlog.testing.capture_logs() as logs:
        structlog.get_logger().info("order_created", order_id=42)

    assert logs == [{"event": "order_created", "order_id": 42, "log_level": "info"}]


def test_loguru_with_list_sink():
    records = []
    sink_id = logger.add(lambda message: records.append(message.record), level="INFO")
    try:
        logger.bind(order_id=42).info("order_created")
    finally:
        logger.remove(sink_id)

    [record] = records
    assert record["message"] == "order_created"
    assert record["extra"] == {"order_id": 42}
