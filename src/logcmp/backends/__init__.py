"""3つのライブラリを同じ形で呼べるようにした入口。

どのバックエンドも次の5つを持つ。

- configure(stream, *, json_output=True, level="INFO")
- info(event, **fields) / debug(event, **fields)
- exception(event, **fields)  except 節の中で呼ぶ
- bound(**fields)  with 文の中のログに共通の項目を付ける

JSON 出力は全バックエンドで次のキーにそろえている。
time, level, logger, event, それ以外は呼び出し側が渡した項目。
例外があるときは exception キーにトレースバックの文字列が入る。
"""

from types import ModuleType

from logcmp.backends import loguru_backend, stdlib_json, structlog_backend

BACKENDS: dict[str, ModuleType] = {
    "stdlib": stdlib_json,
    "structlog": structlog_backend,
    "loguru": loguru_backend,
}
