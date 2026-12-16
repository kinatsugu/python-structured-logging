"""1回のログ呼び出しにかかる時間を測る。

測るもの
- info: 3つの項目を付けた INFO ログを JSON で書き出す
- debug_skipped: INFO 設定のときに DEBUG ログを呼ぶ（何も書き出さない）

出力先は os.devnull にして、ディスクの速さが結果に混ざらないようにしている。
実行: uv run python bench/bench.py
"""

import os
import platform
import timeit
from collections.abc import Callable
from importlib.metadata import version

import structlog

from logcmp.backends import BACKENDS

NUMBER = 50_000
REPEAT = 7


def measure(fn: Callable[[], None]) -> float:
    best = min(timeit.repeat(fn, number=NUMBER, repeat=REPEAT))
    return best / NUMBER * 1_000_000


def structlog_native(devnull) -> tuple[Callable[[], None], Callable[[], None]]:
    structlog.reset_defaults()
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", key="time"),
            structlog.processors.JSONRenderer(ensure_ascii=False),
        ],
        wrapper_class=structlog.make_filtering_bound_logger("INFO"),
        logger_factory=structlog.WriteLoggerFactory(file=devnull),
        cache_logger_on_first_use=True,
    )
    log = structlog.get_logger()
    return (
        lambda: log.info("order_created", order_id=42, amount=1980, user="alice"),
        lambda: log.debug("hidden", order_id=42),
    )


def main() -> None:
    rows: list[tuple[str, float, float]] = []
    with open(os.devnull, "w") as devnull:
        for name, backend in BACKENDS.items():
            backend.configure(devnull)
            info = measure(
                lambda b=backend: b.info("order_created", order_id=42, amount=1980, user="alice")
            )
            skipped = measure(lambda b=backend: b.debug("hidden", order_id=42))
            rows.append((name, info, skipped))

        BACKENDS["structlog"].configure(devnull)
        rows.append(
            (
                "structlog (呼ぶたびに get_logger する書き方)",
                measure(
                    lambda: structlog.get_logger("app").info(
                        "order_created", order_id=42, amount=1980, user="alice"
                    )
                ),
                measure(lambda: structlog.get_logger("app").debug("hidden", order_id=42)),
            )
        )

        info_fn, debug_fn = structlog_native(devnull)
        rows.append(
            ("structlog (標準 logging を通さない構成)", measure(info_fn), measure(debug_fn))
        )

    print(f"Python {platform.python_version()} / {platform.machine()}")
    print(
        f"structlog {version('structlog')}, python-json-logger {version('python-json-logger')}, "
        f"loguru {version('loguru')}"
    )
    print(f"{NUMBER} 回 x {REPEAT} セットのうち最速のセットから、1回あたりの時間を出している\n")
    print("| 構成 | info を JSON で出力 (µs) | 出力しない debug (µs) |")
    print("|---|---:|---:|")
    for name, info, skipped in rows:
        print(f"| {name} | {info:.2f} | {skipped:.3f} |")


if __name__ == "__main__":
    main()
