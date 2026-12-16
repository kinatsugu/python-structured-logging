# 書き方早見表

同じことを3つのライブラリでどう書くかを、操作ごとに並べた表です。比較の結果や理由は [README](../README.md) にあります。

ここに載せたコードは [examples/minimal/](../examples/minimal/) にそのまま動くファイルとして置いてあり、[tests/test_minimal_examples.py](../tests/test_minimal_examples.py) で毎回動作を確かめています。

```bash
uv run python examples/minimal/structlog_minimal.py
```

## 一覧

| やりたいこと | 標準 logging + python-json-logger | structlog | loguru |
|---|---|---|---|
| ロガーを用意する | `log = logging.getLogger("app")` | `log = structlog.get_logger("app")` | `from loguru import logger` |
| 項目を付けて出す | `log.info("order_created", extra={"order_id": 42})` | `log.info("order_created", order_id=42)` | `logger.info("order_created", order_id=42)` |
| with 文の中のログに項目を付ける | ContextVar と Filter を自作する | `with structlog.contextvars.bound_contextvars(request_id="r1"):` | `with logger.contextualize(request_id="r1"):` |
| 1つのロガーに項目を付ける | `logging.LoggerAdapter(log, {"user": "a"})` | `log = log.bind(user="a")` | `log = logger.bind(user="a")` |
| 例外をトレースバック付きで出す | `log.exception("failed")` | `log.exception("failed")` | `logger.exception("failed")` |
| 出力するレベルを決める | `logging.basicConfig(level=logging.INFO)` | `make_filtering_bound_logger(logging.INFO)` | `logger.add(sink, level="INFO")` |
| 他ライブラリのログも JSON にする | 設定不要 | `ProcessorFormatter` を標準 logging のハンドラーに付ける | `InterceptHandler` を標準 logging に付ける |
| 開発向けの見やすい表示にする | `logging.Formatter` に替える（項目は表示されない） | `structlog.dev.ConsoleRenderer()` に替える | `logger.add(sys.stderr)`（初期設定のまま） |
| テストでログを確かめる | pytest の `caplog` | `structlog.testing.capture_logs()` | 一覧に追加するシンクを `logger.add()` で付ける |

## 1. JSON で出力する設定

プログラムの最初に1回だけ書く設定です。3つとも「他ライブラリのログも同じ JSON にする」ところまで含めています。

### 標準 logging + python-json-logger

```python
import logging
import sys

from pythonjsonlogger.json import JsonFormatter

handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(
    JsonFormatter(
        "{asctime}{levelname}{name}{message}",
        style="{",
        rename_fields={"levelname": "level", "message": "event", "exc_info": "exception"},
        json_ensure_ascii=False,
    )
)
logging.basicConfig(handlers=[handler], level=logging.INFO, force=True)
```

`"{asctime}{levelname}{name}{message}"` は、JSON に入れる標準の項目を並べたものです。`rename_fields` で JSON のキー名を変えられます。`json_ensure_ascii=False` を付けないと、日本語が `注` のような形で出力されます。

### structlog

```python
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
```

structlog はログを辞書にして `processors` に並べた関数に順番に通し、最後の関数が文字列にします。`shared` はリクエスト ID を足す、レベルを足す、時刻を足す、という3つの処理です。`foreign_pre_chain=shared` を書くと、他ライブラリのログにも同じ処理がかかります。

他ライブラリのログをまとめる必要がなければ、次の短い設定で済みます。速さも約3倍になります（[README の速さの節](../README.md#6-速さ)）。

```python
structlog.configure(
    processors=[
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.JSONRenderer(ensure_ascii=False),
    ],
    wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
    cache_logger_on_first_use=True,
)
```

### loguru

```python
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
```

loguru には `logger.add(sys.stdout, serialize=True)` という JSON 出力の設定もあります。ただしその JSON は `{"text": ..., "record": {...}}` という入れ子の形で、渡した項目は `record.extra` の下に入ります。ここでは項目を一番上の階層に置きたいので、`to_json` で組み立てています。`InterceptHandler` は loguru のドキュメントにある、標準 logging のログを loguru に送り直すクラスです。

## 2. 項目を付けて出す

```python
# 標準 logging
log.info("order_created", extra={"order_id": 42, "amount": 1980})

# structlog
log.info("order_created", order_id=42, amount=1980)

# loguru
logger.info("order_created", order_id=42, amount=1980)
```

structlog の出力は次のようになります。

```json
{"order_id": 42, "amount": 1980, "event": "order_created", "level": "info", "timestamp": "2026-12-16T15:52:39.211856Z"}
```

標準 logging の `extra` には `name` や `message` のように LogRecord がもともと持っている名前を使えません。使うと `KeyError` になります。

loguru はメッセージの中の `{}` を引数で置き換えます。`logger.info("{} 件", 3)` は「3 件」になります。そのため、メッセージに `{` を含め、さらに項目も渡すとエラーになることがあります。

## 3. with 文の中のログに項目を付ける

Web アプリでリクエスト ID を全ログに付けるときに使います。スレッドや asyncio のタスクごとに値が分かれます。

```python
# structlog
with structlog.contextvars.bound_contextvars(request_id="req-123"):
    log.info("order_loaded", order_id=42)

# loguru
with logger.contextualize(request_id="req-123"):
    logger.info("order_loaded", order_id=42)
```

標準 logging にはこの機能がないので、`ContextVar` に値を入れ、ログを出すたびに `Filter` で取り出して付けます。

```python
from contextvars import ContextVar

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


handler.addFilter(RequestIdFilter())

token = request_id_var.set("req-123")
try:
    log.info("order_loaded", extra={"order_id": 42})
finally:
    request_id_var.reset(token)
```

`reset(token)` で元の値に戻さないと、次のリクエストに前のリクエストの ID が残ることがあります。

## 4. 1つのロガーに項目を付ける

with 文ではなく、ロガーそのものに項目を付けておく方法です。そのロガーで出すログには毎回その項目が付きます。

```python
# 標準 logging
user_log = logging.LoggerAdapter(log, {"user": "alice"})
user_log.info("login")

# structlog
user_log = log.bind(user="alice")
user_log.info("login")

# loguru
user_log = logger.bind(user="alice")
user_log.info("login")
```

標準 logging の `LoggerAdapter` は呼び出し側で `extra=` を渡すとアダプターの項目が消えます（Python 3.13 からは `merge_extra=True` を付けると両方残ります）。

## 5. 例外をトレースバック付きで出す

`except` 節の中で呼ぶと、トレースバックが `exception` に入ります。

```python
try:
    int("abc")
except ValueError:
    log.exception("order_failed", extra={"order_id": 42})  # 標準 logging
    log.exception("order_failed", order_id=42)  # structlog
    logger.exception("order_failed", order_id=42)  # loguru
```

structlog の出力は次のようになります。

```json
{"order_id": 42, "event": "order_failed", "level": "error", "exception": "Traceback (most recent call last):\n  ...\nValueError: invalid literal for int() with base 10: 'abc'"}
```

## 6. 開発中は見やすい表示にする

```python
# 標準 logging: ふつうの Formatter に替える（extra の項目は表示されない）
handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))

# structlog: JSONRenderer を ConsoleRenderer に替える
structlog.dev.ConsoleRenderer()

# loguru: logger.remove() を呼ばなければ、最初から色付きの表示になる
logger.add(sys.stderr, level="DEBUG")
```

本番と開発で切り替えるときは、環境変数を見て設定を変えます。このリポジトリでは `LOG_FORMAT=console` のときに開発向けの表示にしています（[src/logcmp/backends/](../src/logcmp/backends/)）。

## 7. テストでログを確かめる

```python
# 標準 logging: pytest の caplog
def test_log(caplog):
    with caplog.at_level(logging.INFO):
        log.info("order_created", extra={"order_id": 42})
    assert caplog.records[0].order_id == 42


# structlog: capture_logs
def test_log():
    with structlog.testing.capture_logs() as logs:
        structlog.get_logger().info("order_created", order_id=42)
    assert logs == [{"event": "order_created", "order_id": 42, "log_level": "info"}]


# loguru: 一覧に追加するシンク
def test_log():
    records = []
    sink_id = logger.add(lambda m: records.append(m.record))
    try:
        logger.info("order_created", order_id=42)
    finally:
        logger.remove(sink_id)
    assert records[0]["extra"] == {"order_id": 42}
```

## つまずきやすいところ

| ライブラリ | 起きること | 対処 |
|---|---|---|
| 共通 | `uvicorn app:app` のようにコマンドで起動すると、uvicorn のログが JSON にならない | `uvicorn.run(app, log_config=None)` で起動する |
| 共通 | uvicorn のログに `color_message` という項目が入る | JSON にする前に取り除く |
| 標準 logging | `extra` に `name` や `message` を使うと `KeyError` | 別の名前にする |
| 標準 logging | `json_ensure_ascii=False` を付けないと日本語が `\uXXXX` になる | 付ける |
| structlog | 関数の中で毎回 `structlog.get_logger()` を呼ぶと、出力しないログでも約6倍遅い | モジュールの先頭で1回だけ呼ぶ |
| structlog | `structlog.stdlib.BoundLogger` と `filter_by_level` の組み合わせは、出力しないログでも約6倍遅い | `make_filtering_bound_logger(レベル)` を使う |
| loguru | メッセージの `{}` が引数で置き換えられる | メッセージを固定の名前にする |
| loguru | 開発向け表示の例外に変数の値まで出る（`diagnose=True`） | 本番では `diagnose=False` にする |
| loguru | `serialize=True` の JSON は入れ子の形になる | 自分で JSON を組み立てる |
