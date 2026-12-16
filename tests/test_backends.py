"""3つのバックエンドに同じテストを流し、出力の形がそろっていることを確かめる。"""

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor


def test_fields_become_top_level_json_keys(backend, stream, read_json):
    backend.configure(stream)

    backend.info("order_created", order_id=42, amount=1980)

    [line] = read_json()
    assert line["event"] == "order_created"
    assert line["level"] == "info"
    assert line["order_id"] == 42
    assert line["amount"] == 1980
    assert "time" in line


def test_non_ascii_is_written_as_is(backend, stream):
    backend.configure(stream)

    backend.info("注文を作成しました")

    assert "注文を作成しました" in stream.getvalue()


def test_debug_is_dropped_at_info_level(backend, stream, read_json):
    backend.configure(stream, level="INFO")

    backend.debug("hidden")
    backend.info("shown")

    assert [line["event"] for line in read_json()] == ["shown"]


def test_bound_fields_apply_only_inside_with_block(backend, stream, read_json):
    backend.configure(stream)

    with backend.bound(request_id="r-1"):
        backend.info("inside")
    backend.info("outside")

    inside, outside = read_json()
    assert inside["request_id"] == "r-1"
    assert "request_id" not in outside


def test_bound_fields_do_not_leak_between_threads(backend, stream, read_json):
    backend.configure(stream)

    def handle(request_id: str) -> None:
        with backend.bound(request_id=request_id):
            backend.info("handled", expected=request_id)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(handle, [f"r-{i}" for i in range(50)]))

    lines = read_json()
    assert len(lines) == 50
    assert all(line["request_id"] == line["expected"] for line in lines)


def test_bound_fields_do_not_leak_between_asyncio_tasks(backend, stream, read_json):
    backend.configure(stream)

    async def handle(request_id: str) -> None:
        with backend.bound(request_id=request_id):
            await asyncio.sleep(0)
            backend.info("handled", expected=request_id)

    async def main() -> None:
        await asyncio.gather(*(handle(f"r-{i}") for i in range(50)))

    asyncio.run(main())

    lines = read_json()
    assert len(lines) == 50
    assert all(line["request_id"] == line["expected"] for line in lines)


def test_stdlib_logs_from_other_libraries_use_same_json(backend, stream, read_json):
    backend.configure(stream)

    with backend.bound(request_id="r-1"):
        logging.getLogger("some.library").warning("retrying")

    [line] = read_json()
    assert line["event"] == "retrying"
    assert line["level"] == "warning"
    assert line["logger"] == "some.library"
    assert line["request_id"] == "r-1"


def test_exception_fits_in_one_json_line(backend, stream, read_json):
    backend.configure(stream)

    try:
        int("not a number")
    except ValueError:
        backend.exception("payment_failed", order_id=42)

    [line] = read_json()
    assert line["level"] == "error"
    assert line["order_id"] == 42
    assert "ValueError: invalid literal" in line["exception"]


def test_console_mode_is_human_readable(backend, stream):
    backend.configure(stream, json_output=False)

    backend.info("order_created", order_id=42)

    text = stream.getvalue()
    assert not text.startswith("{")
    assert "order_created" in text
    assert "42" in text


def test_uvicorn_color_message_extra_is_dropped(backend, stream, read_json):
    backend.configure(stream)

    logging.getLogger("uvicorn.error").info(
        "Started server process [%d]", 1, extra={"color_message": "\x1b[36m%d\x1b[0m"}
    )

    [line] = read_json()
    assert line["event"] == "Started server process [1]"
    assert "color_message" not in line
