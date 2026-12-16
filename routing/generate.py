"""ルーティングの検証用に、決まった内容の JSON ログをファイルへ書き出す。

uv run python routing/generate.py --out routing/var/log/app.log
--repeat を付けると同じ6行を何回も書き、性能の測定に使える。
"""

import argparse
import logging
from pathlib import Path

from logcmp.backends import structlog_backend as log


def write_scenario() -> None:
    log.debug("cache_miss", key="order:42")
    log.info("order_created", order_id=42, amount=1980)
    log.info("request_finished", method="GET", path="/orders/42", status=200, duration_ms=1.8)
    log.info("user_registered", user_id=7, email="taro.yamada@example.com")
    logging.getLogger("payment.sdk").warning("retrying")
    try:
        raise TimeoutError("payment gateway timed out")
    except TimeoutError:
        log.exception("payment_failed", order_id=42)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--service", default="orders")
    args = parser.parse_args()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("a", encoding="utf-8") as stream:
        log.configure(stream, level="DEBUG")
        with log.bound(service=args.service):
            for _ in range(args.repeat):
                write_scenario()


if __name__ == "__main__":
    main()
