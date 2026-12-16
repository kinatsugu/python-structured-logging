"""loguru。JSON の形をほかの2つにそろえるため、シンクで自前に組み立てる。"""

import inspect
import json
import logging
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, TextIO

from loguru import logger

LOGGER_NAME = "app"


def _to_json(record: dict[str, Any]) -> str:
    extra = dict(record["extra"])
    payload: dict[str, Any] = {
        "time": record["time"].isoformat(),
        "level": record["level"].name.lower(),
        "logger": extra.pop("logger_name", LOGGER_NAME),
        "event": record["message"],
        **extra,
    }
    exc = record["exception"]
    if exc is not None:
        payload["exception"] = "".join(
            traceback.format_exception(exc.type, exc.value, exc.traceback)
        ).rstrip()
    return json.dumps(payload, ensure_ascii=False, default=str)


class InterceptHandler(logging.Handler):
    """標準 logging に来たログを loguru に流し直す。loguru の公式ドキュメントにある方法。"""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level: str | int = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        frame, depth = inspect.currentframe(), 0
        while frame and (depth == 0 or frame.f_code.co_filename == logging.__file__):
            frame = frame.f_back
            depth += 1
        logger.bind(logger_name=record.name).opt(depth=depth, exception=record.exc_info).log(
            level, record.getMessage()
        )


def configure(stream: TextIO, *, json_output: bool = True, level: str = "INFO") -> None:
    logger.remove()
    if json_output:
        logger.add(lambda msg: stream.write(_to_json(msg.record) + "\n"), level=level)
    else:
        logger.add(
            stream,
            level=level,
            colorize=False,
            format="{time:YYYY-MM-DD HH:mm:ss} {level: <8} {message} {extra}",
        )
    logging.basicConfig(handlers=[InterceptHandler()], level=0, force=True)


def info(event: str, **fields: Any) -> None:
    logger.info(event, **fields)


def debug(event: str, **fields: Any) -> None:
    logger.debug(event, **fields)


def exception(event: str, **fields: Any) -> None:
    logger.exception(event, **fields)


@contextmanager
def bound(**fields: Any) -> Iterator[None]:
    with logger.contextualize(**fields):
        yield
