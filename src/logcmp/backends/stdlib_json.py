"""標準 logging + python-json-logger。"""

import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any, TextIO

from pythonjsonlogger.json import JsonFormatter

LOGGER_NAME = "app"
_context: ContextVar[Mapping[str, Any]] = ContextVar("log_context", default=MappingProxyType({}))
_logger = logging.getLogger(LOGGER_NAME)


class ContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        for key, value in _context.get().items():
            setattr(record, key, value)
        return True


class AppJsonFormatter(JsonFormatter):
    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        return datetime.fromtimestamp(record.created, UTC).isoformat()

    def add_fields(
        self, log_data: dict[str, Any], record: logging.LogRecord, message_dict: dict[str, Any]
    ) -> None:
        super().add_fields(log_data, record, message_dict)
        log_data["level"] = log_data["level"].lower()
        log_data.pop("color_message", None)


class PlainWithExtras(logging.Formatter):
    _standard = set(vars(logging.makeLogRecord({}))) | {"message", "asctime"}

    def format(self, record: logging.LogRecord) -> str:
        base = super().format(record)
        extras = {k: v for k, v in vars(record).items() if k not in self._standard}
        if not extras:
            return base
        return base + " " + " ".join(f"{k}={v!r}" for k, v in extras.items())


def configure(stream: TextIO, *, json_output: bool = True, level: str = "INFO") -> None:
    handler = logging.StreamHandler(stream)
    if json_output:
        handler.setFormatter(
            AppJsonFormatter(
                "{asctime}{levelname}{name}{message}",
                style="{",
                rename_fields={
                    "asctime": "time",
                    "levelname": "level",
                    "name": "logger",
                    "message": "event",
                    "exc_info": "exception",
                },
                json_ensure_ascii=False,
            )
        )
    else:
        handler.setFormatter(PlainWithExtras("%(asctime)s %(levelname)-8s %(name)s %(message)s"))
    handler.addFilter(ContextFilter())

    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)


def info(event: str, **fields: Any) -> None:
    _logger.info(event, extra=fields)


def debug(event: str, **fields: Any) -> None:
    _logger.debug(event, extra=fields)


def exception(event: str, **fields: Any) -> None:
    _logger.exception(event, extra=fields)


@contextmanager
def bound(**fields: Any) -> Iterator[None]:
    token = _context.set({**_context.get(), **fields})
    try:
        yield
    finally:
        _context.reset(token)
