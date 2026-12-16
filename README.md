# python-structured-logging

Python で構造化ログを出す3つの方法を、同じテストと同じベンチマークで比べた検証リポジトリです。

| ライブラリ | どんなものか | 検証したバージョン |
|---|---|---|
| [標準 logging](https://docs.python.org/ja/3/library/logging.html) + [python-json-logger](https://github.com/nhairs/python-json-logger) | Python に最初から入っている logging に、JSON で出力する部品だけを足す構成 | python-json-logger 4.2.0 |
| [structlog](https://www.structlog.org/) | 構造化ログのために作られたライブラリ。ログを辞書として組み立ててから出力する | 26.1.0 |
| [loguru](https://github.com/Delgan/loguru) | 設定を少なくして書きやすさを重視したライブラリ | 0.8.0 |

それぞれのライブラリの書き方だけをすぐ見たいときは、[書き方早見表](docs/cheatsheet.md) を見てください。

出力したログを Fluent Bit や Vector で受け取り、出し先を振り分ける検証は [routing/](routing/README.md) にあります。

## 構造化ログとは

ふつうのログは人が読む1行の文章です。

```text
2026-12-16 10:00:00 INFO 注文 42 を作成しました（金額 1980 円, リクエスト req-123）
```

構造化ログは同じ内容を項目名と値の組で書き出します。このリポジトリでは JSON にしています。

```json
{"time": "2026-12-16T10:00:00+00:00", "level": "info", "event": "order_created", "order_id": 42, "amount": 1980, "request_id": "req-123"}
```

文章のログから「金額が 1000 円以上の注文」を探すには、文章の形に合わせた正規表現を書く必要があります。JSON なら `amount >= 1000` のように項目を指定して検索できます。Datadog や Google Cloud Logging のようなログ管理サービスも JSON の項目を検索条件に使えるので、サーバーで動くアプリでは構造化ログがよく使われます。

## 結論

| こういうとき | おすすめ |
|---|---|
| 依存ライブラリを増やしたくない、または既存のアプリに後から JSON 出力を足したい | 標準 logging + python-json-logger |
| 新しく作るアプリで、ログの項目をきちんと設計して運用したい | structlog |
| 小さなツールやスクリプトを、少ない設定で書き始めたい | loguru |

この検証で決めた8つの観点のうち、「JSON で出す」「リクエスト ID を全ログに付ける」「他ライブラリのログも同じ形式にする」「例外を1行に収める」は3つとも実現できました。違いが出たのは、そこまでに必要な設定の量、コードの書き方、速さです。

- 標準 logging は1回のログ出力がいちばん速く（約 12 マイクロ秒）、追加で入れるのは python-json-logger だけです。一方で、項目を付けるたびに `extra={...}` と書く必要があり、リクエスト ID を全ログに付ける仕組みは自分で作ります（このリポジトリでは十数行）。
- structlog は `log.info("order_created", order_id=42)` のように項目をそのまま渡せて、リクエスト ID を付ける仕組みもテスト用の道具も最初から入っています。標準 logging と組み合わせる構成では1回あたり約 20 マイクロ秒かかり、3つの中でいちばん遅くなりました。標準 logging を通さない構成にすると約 6 マイクロ秒で、いちばん速くなります。
- loguru は書き方が structlog に近く、開発中の表示がカラー付きで見やすいです。ただし loguru が標準で出す JSON は形が独特なので、このリポジトリの形にそろえるために JSON を組み立てる関数を自分で書きました（約 20 行）。

## 観点ごとの比較

| 観点 | 標準 logging + python-json-logger | structlog | loguru |
|---|---|---|---|
| 1. 項目を付けて書く | `extra={"order_id": 42}` | `order_id=42` | `order_id=42` |
| 2. JSON と開発向け表示の切り替え | できる。開発向け表示で項目を出すには自作が必要 | できる。`ConsoleRenderer` に替えるだけ | できる。JSON の形をそろえるには自作が必要 |
| 3. リクエスト ID を全ログに付ける | 自作（ContextVar + Filter） | 標準機能（`bound_contextvars`） | 標準機能（`contextualize`） |
| 4. 他ライブラリのログを同じ形式に | そのまま同じ形式になる | `ProcessorFormatter` を設定する | `InterceptHandler` を設定する |
| 5. 例外を1行の JSON に | できる | できる | できる（JSON の組み立てを自作） |
| 6. 速さ（info を JSON で出力） | 約 12 µs | 約 20 µs（標準 logging を通さなければ約 6 µs） | 約 15 µs |
| 7. テストでログを確かめる | pytest の `caplog` | `structlog.testing.capture_logs` | 一覧に追加するシンクを自分で付ける |
| 8. FastAPI に組み込む | できる | できる | できる |

3つのライブラリは [src/logcmp/backends/](src/logcmp/backends/) に同じ形の関数（`configure`、`info`、`debug`、`exception`、`bound`）として実装しました。[tests/test_backends.py](tests/test_backends.py) の同じテストを3つすべてに流しています。

### 1. 項目を付けて書く

```python
# 標準 logging
logger.info("order_created", extra={"order_id": 42, "amount": 1980})

# structlog
log.info("order_created", order_id=42, amount=1980)

# loguru
logger.info("order_created", order_id=42, amount=1980)
```

structlog と loguru は関数の引数として項目を渡せます。標準 logging は `extra` という辞書にまとめて渡す決まりです。

loguru には注意点が1つあります。loguru は引数を渡されると、メッセージの中の `{}` をその引数で置き換えようとします（`str.format` と同じ動き）。そのため、メッセージに `{` を含めるとエラーになったり文字列が変わったりします。このリポジトリではメッセージを `order_created` のような固定の名前にしてこの問題を避けています。

### 2. JSON と開発向け表示の切り替え

本番では JSON、手元で開発するときは人が読みやすい表示にしたい、というのはよくある要望です。`uv run python examples/compare.py console` を実行すると、3つの開発向け表示を並べて見られます。

```text
# structlog（ConsoleRenderer）
[info     ] order_created                  [app] amount=1980 order_id=42 request_id=req-123

# loguru
2026-12-16 15:31:44 INFO     order_created {'request_id': 'req-123', 'order_id': 42, 'amount': 1980}

# 標準 logging（PlainWithExtras を自作）
2026-12-16 15:31:44,605 INFO     app order_created order_id=42 amount=1980 request_id='req-123'
```

標準 logging のふつうの `Formatter` は `extra` で渡した項目を表示しません。項目を表示するために、[stdlib_json.py](src/logcmp/backends/stdlib_json.py) で `PlainWithExtras` という Formatter を書きました。

loguru の開発向け表示は、例外が起きたときにトレースバックの各行で変数の値まで表示します（`diagnose=True` が標準の設定）。原因を調べるときには便利ですが、パスワードなどの値もログに出てしまうので、本番では `diagnose=False` にするよう loguru のドキュメントにも書かれています。

### 3. リクエスト ID を全ログに付ける

Web アプリでは、1つのリクエストの間に出たログをあとでまとめて探せるように、すべてのログに同じリクエスト ID を付けます。関数を呼ぶたびに `request_id=...` を渡すのは手間なので、「この with 文の中で出たログには自動で付ける」という仕組みを使います。

```python
# structlog
with structlog.contextvars.bound_contextvars(request_id="req-123"):
    log.info("order_created")  # request_id が自動で付く

# loguru
with logger.contextualize(request_id="req-123"):
    logger.info("order_created")
```

どちらも内部で Python の `contextvars` を使っています。`contextvars` に入れた値はスレッドごと、asyncio のタスクごとに別々に保たれるので、同時に処理しているリクエストの ID が混ざりません。テストでは 50 個のスレッドと 50 個の asyncio タスクを同時に動かし、3つすべてで ID が混ざらないことを確かめています。

標準 logging にはこの仕組みがないので、`ContextVar` と `logging.Filter` を組み合わせて自作しました（[stdlib_json.py](src/logcmp/backends/stdlib_json.py) の `ContextFilter` と `bound`）。

### 4. 他ライブラリのログを同じ形式にする

uvicorn や requests のようなライブラリは、標準 logging でログを出します。自分のアプリのログだけを JSON にしても、ライブラリのログが文章のままだと、ログ管理サービスで検索するときに形式が混ざって扱いにくくなります。

- 標準 logging の構成では、ライブラリのログも同じ仕組みを通るので、設定を足さなくても同じ JSON になります。
- structlog は標準 logging のハンドラーに `structlog.stdlib.ProcessorFormatter` を設定すると、ライブラリのログも structlog と同じ処理を通って JSON になります。
- loguru は標準 logging に来たログを loguru に送り直す `InterceptHandler` を設定します。loguru のドキュメントに載っている方法です。

実際に uvicorn で動かして、2つのことに気づきました。

1. `uvicorn logcmp.app:app` のようにコマンドで起動すると、uvicorn は自分のロガーに専用のハンドラーを付け、ログをルートロガーに渡さない設定にします。そのため、3つのどれを使っても uvicorn の起動ログやアクセスログは JSON になりませんでした。このリポジトリでは `uvicorn.run(app, log_config=None)` で起動し、uvicorn にログの設定をさせないことで、uvicorn のログも同じ JSON にしています（[app.py](src/logcmp/app.py)）。
2. uvicorn はログに `color_message`（色付けの制御文字を含む文字列）という項目を付けます。標準 logging と structlog の構成ではこれがそのまま JSON に入ったので、取り除く処理を足しました。

### 5. 例外を1行の JSON に収める

ふつうのトレースバックは複数行なので、ログ管理サービスでは1つのエラーが何行もの別々のログに分かれてしまうことがあります。3つとも、トレースバックを `exception` という項目に文字列として入れ、1行の JSON にできました。

```json
{"level": "error", "event": "order_failed", "order_id": 42, "exception": "Traceback (most recent call last):\n  ...\nValueError: invalid literal for int() with base 10: 'abc'"}
```

### 6. 速さ

[bench/bench.py](bench/bench.py) で、1回のログ呼び出しにかかる時間を測りました。µs（マイクロ秒）は 100 万分の 1 秒です。出力先は `os.devnull` にして、ディスクの書き込みの速さが結果に入らないようにしています。

```text
Python 3.13.18 / x86_64 (Intel Xeon 2.30GHz, 4 コア)
structlog 26.1.0, python-json-logger 4.2.0, loguru 0.8.0
50000 回 x 7 セットのうち最速のセットから、1回あたりの時間を出している
```

| 構成 | info を JSON で出力 (µs) | 出力しない debug (µs) |
|---|---:|---:|
| 標準 logging + python-json-logger | 11.86 | 0.139 |
| structlog（標準 logging と組み合わせる構成） | 19.62 | 0.319 |
| loguru | 15.27 | 0.297 |
| structlog（呼ぶたびに `get_logger` する書き方） | 23.48 | 1.786 |
| structlog（標準 logging を通さない構成） | 5.85 | 0.182 |

「出力しない debug」はログのレベルを INFO にした状態で `debug()` を呼んだときの時間です。本番では debug ログを出さないことが多いので、この時間が短いほど、コードに debug ログをたくさん書いても本番の速さに影響しにくくなります。

structlog は設定によって速さが大きく変わりました。

- 標準 logging を通さず、structlog だけで JSON を書き出す構成にすると約 6 µs で、表の中でいちばん速くなります。ただしこの構成では他ライブラリのログを同じ形式にすること（観点4）ができません。
- `structlog.get_logger()` を呼ぶたびに実行する書き方では、出力しない debug に約 1.8 µs かかり、ロガーを1回だけ作って使い回す書き方（約 0.3 µs）の約 6 倍になりました。`get_logger()` は呼ばれるたびに新しいオブジェクトを作り、設定の `cache_logger_on_first_use=True` はそのオブジェクトの中でしか効かないためです。モジュールの先頭で `log = structlog.get_logger()` と1回だけ書くと速くなります。

速さの差は1回あたり 10 µs 前後です。1秒間に 1000 回ログを出すアプリでも、差は1秒あたり合計 10 ミリ秒程度なので、多くのアプリではライブラリを選ぶ決め手になりません。ログを非常に多く出す処理でだけ気にすれば十分です。

GitHub Actions でも毎回このベンチマークを実行し、結果を実行結果のページ（Summary）に出しています。

### 7. テストでログを確かめる

「エラーのときにこのログが出ること」をテストで確かめたいときの方法です（[tests/test_native_helpers.py](tests/test_native_helpers.py)）。

```python
# 標準 logging: pytest に最初からある caplog を使う
with caplog.at_level(logging.INFO):
    log.info("order_created", extra={"order_id": 42})
assert caplog.records[0].order_id == 42

# structlog: ログを辞書の一覧として受け取れる
with structlog.testing.capture_logs() as logs:
    structlog.get_logger().info("order_created", order_id=42)
assert logs == [{"event": "order_created", "order_id": 42, "log_level": "info"}]

# loguru: ログを一覧に追加する出力先（シンク）を自分で付ける
records = []
sink_id = logger.add(lambda m: records.append(m.record))
```

structlog の `capture_logs` は出力の形式に関係なく「どの項目が付いたか」を辞書で比べられるので、3つの中でいちばん書きやすく感じました。

### 8. FastAPI に組み込む

[src/logcmp/app.py](src/logcmp/app.py) は、3つのどれでも動く小さな FastAPI アプリです。ミドルウェアでリクエストごとに `request_id` を決め、そのリクエストの間に出たすべてのログに付けます。

```bash
LOG_BACKEND=structlog uv run python -m logcmp.app
curl -H "x-request-id: req-abc" localhost:8000/orders/7
```

```json
{"order_id": 7, "event": "order_loaded", "request_id": "req-abc", "level": "info", "logger": "app", "time": "2026-12-16T15:34:29.459782Z"}
{"method": "GET", "path": "/orders/7", "status": 200, "duration_ms": 1.75, "event": "request_finished", "request_id": "req-abc", "level": "info", "logger": "app", "time": "2026-12-16T15:34:29.460490Z"}
```

`LOG_BACKEND` を `stdlib` か `loguru` にすると、同じアプリを別のライブラリで動かせます。`LOG_FORMAT=console` を付けると開発向けの表示になります。[tests/test_app.py](tests/test_app.py) では、3つすべてで「1つのリクエストのログに同じ request_id が付くこと」と「処理されなかった例外がトレースバック付きで残ること」を確かめています。

## 試し方

[uv](https://docs.astral.sh/uv/) を使います。

```bash
uv sync
uv run pytest -v                          # 3つのライブラリに同じテストを流す
uv run python examples/compare.py         # 同じログを3つの JSON で並べて表示
uv run python examples/compare.py console # 開発向けの表示
uv run python bench/bench.py              # ベンチマーク
```

## ディレクトリ構成

```text
src/logcmp/
  backends/
    stdlib_json.py        標準 logging + python-json-logger
    structlog_backend.py  structlog（標準 logging と組み合わせる構成）
    loguru_backend.py     loguru
  app.py                  FastAPI のサンプルアプリ
tests/
  test_backends.py        3つに同じテストを流す
  test_native_helpers.py  ライブラリごとのテスト用の道具
  test_app.py             FastAPI に組み込んだときのテスト
  test_minimal_examples.py 早見表のコードが動くことのテスト
  test_routing.py         Fluent Bit と Vector の振り分けのテスト（ROUTING_E2E=1）
  test_cloudwatch.py      CloudWatch Logs での取り出しと伏せ字のテスト（CLOUDWATCH_E2E=1、AWS Emulator を使う）
examples/compare.py       出力を並べて見るスクリプト
examples/minimal/         ライブラリごとの最小コード（早見表と同じもの）
docs/cheatsheet.md        書き方早見表
bench/bench.py            ベンチマーク
routing/                  Fluent Bit と Vector によるログのルーティング（CloudWatch Logs との比較も）
```

## 出力をそろえるために決めたこと

比べやすくするため、3つの JSON 出力を次の形にそろえました。

| キー | 中身 |
|---|---|
| `time` | 時刻（ISO 8601 形式、UTC） |
| `level` | ログのレベル（小文字） |
| `logger` | ログを出したロガーの名前 |
| `event` | 何が起きたかを表す名前（`order_created` など） |
| `exception` | 例外があるときだけ入る、トレースバックの文字列 |
| そのほか | 呼び出し側が渡した項目（`order_id` など） |

`message` ではなく `event` という名前にしたのは、structlog の標準の名前に合わせたためです。「注文 42 を作成しました」のような文章ではなく `order_created` のような固定の名前にしておくと、検索や集計で同じ種類のログをまとめやすくなります。
