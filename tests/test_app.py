"""FastAPI に組み込んだとき、1つのリクエストのログが request_id でまとまることを確かめる。"""

import pytest
from fastapi.testclient import TestClient

from logcmp.app import create_app


def test_logs_in_one_request_share_request_id(backend, stream, read_json):
    backend.configure(stream)
    client = TestClient(create_app(backend))

    response = client.get("/orders/7", headers={"x-request-id": "req-abc"})

    assert response.status_code == 200
    assert response.headers["x-request-id"] == "req-abc"
    events = {line["event"]: line for line in read_json() if line["logger"] == "app"}
    assert events["order_loaded"]["request_id"] == "req-abc"
    assert events["order_loaded"]["order_id"] == 7
    assert events["request_finished"]["request_id"] == "req-abc"
    assert events["request_finished"]["status"] == 200


def test_unhandled_error_is_logged_with_traceback(backend, stream, read_json):
    backend.configure(stream)
    client = TestClient(create_app(backend))

    with pytest.raises(RuntimeError):
        client.get("/boom", headers={"x-request-id": "req-err"})

    [failed] = [line for line in read_json() if line["event"] == "request_failed"]
    assert failed["request_id"] == "req-err"
    assert "RuntimeError: unexpected" in failed["exception"]
