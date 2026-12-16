import logging
import sys

import structlog

shared = [
    structlog.contextvars.merge_contextvars,
    structlog.processors.add_log_level,
    structlog.processors.TimeStamper(fmt="iso"),
]
structlog.configure(
    processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
    logger_factory=structlog.stdlib.LoggerFactory(),
    wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
    cache_logger_on_first_use=True,
)
handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(
    structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(ensure_ascii=False),
        ],
    )
)
logging.basicConfig(handlers=[handler], level=logging.INFO, force=True)

log = structlog.get_logger("app")

log.info("order_created", order_id=42, amount=1980)

with structlog.contextvars.bound_contextvars(request_id="req-123"):
    log.info("order_loaded", order_id=42)
    logging.getLogger("some.library").warning("retrying")

try:
    int("abc")
except ValueError:
    log.exception("order_failed", order_id=42)
