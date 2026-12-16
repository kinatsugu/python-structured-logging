import logging
import sys
from contextvars import ContextVar

from pythonjsonlogger.json import JsonFormatter

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(
    JsonFormatter(
        "{asctime}{levelname}{name}{message}",
        style="{",
        rename_fields={"levelname": "level", "message": "event", "exc_info": "exception"},
        json_ensure_ascii=False,
    )
)
handler.addFilter(RequestIdFilter())
logging.basicConfig(handlers=[handler], level=logging.INFO, force=True)

log = logging.getLogger("app")

log.info("order_created", extra={"order_id": 42, "amount": 1980})

token = request_id_var.set("req-123")
try:
    log.info("order_loaded", extra={"order_id": 42})
    logging.getLogger("some.library").warning("retrying")
finally:
    request_id_var.reset(token)

try:
    int("abc")
except ValueError:
    log.exception("order_failed", extra={"order_id": 42})
