import inspect
import json
import logging
import traceback

from loguru import logger


def to_json(record) -> str:
    payload = {
        "time": record["time"].isoformat(),
        "level": record["level"].name.lower(),
        "event": record["message"],
        **record["extra"],
    }
    if record["exception"] is not None:
        exc = record["exception"]
        payload["exception"] = "".join(
            traceback.format_exception(exc.type, exc.value, exc.traceback)
        )
    return json.dumps(payload, ensure_ascii=False, default=str)


class InterceptHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        frame, depth = inspect.currentframe(), 0
        while frame and (depth == 0 or frame.f_code.co_filename == logging.__file__):
            frame, depth = frame.f_back, depth + 1
        logger.opt(depth=depth, exception=record.exc_info).log(
            record.levelname, record.getMessage()
        )


logger.remove()
logger.add(lambda message: print(to_json(message.record)), level="INFO")
logging.basicConfig(handlers=[InterceptHandler()], level=0, force=True)

logger.info("order_created", order_id=42, amount=1980)

with logger.contextualize(request_id="req-123"):
    logger.info("order_loaded", order_id=42)
    logging.getLogger("some.library").warning("retrying")

try:
    int("abc")
except ValueError:
    logger.exception("order_failed", order_id=42)
