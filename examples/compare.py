"""同じログを3つのライブラリで出し、出力を並べて見るためのスクリプト。

実行: uv run python examples/compare.py          (JSON)
      uv run python examples/compare.py console  (開発向けの表示)
"""

import logging
import sys

from logcmp.backends import BACKENDS


def main() -> None:
    json_output = sys.argv[1:] != ["console"]
    for name, backend in BACKENDS.items():
        print(f"===== {name} =====", flush=True)
        backend.configure(sys.stdout, json_output=json_output)
        with backend.bound(request_id="req-123"):
            backend.info("order_created", order_id=42, amount=1980)
            logging.getLogger("payment.sdk").warning("retrying")
            try:
                int("abc")
            except ValueError:
                backend.exception("order_failed", order_id=42)
        print(flush=True)


if __name__ == "__main__":
    main()
