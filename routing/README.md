# ログのルーティング（Fluent Bit と Vector）

アプリが出した JSON ログを、ログ収集ツールで受け取り、中身を見て出し先を振り分ける検証です。同じ振り分けを [Fluent Bit](https://fluentbit.io/) と [Vector](https://vector.dev/) の両方で作り、同じテストで確かめました。

| ツール | どんなものか | 検証したバージョン |
|---|---|---|
| Fluent Bit | C で書かれた軽量な収集ツール。Kubernetes のログ収集でよく使われる | 5.2.2 |
| Vector | Rust で書かれた収集ツール。VRL という専用の言語でログを変換する | 0.64.0 |

## ログのルーティングとは

アプリはログを1か所（ファイルや標準出力）に書くだけにして、「どのログをどこへ送るか」は別のツールに任せる、という分け方です。

```text
アプリ ──> app.log ──> 収集ツール ──┬─> errors.jsonl   level が error のログ
                                   ├─> access.jsonl   アクセスログ（request_finished）
                                   └─> Loki           debug 以外のすべて（保管用）
```

こうしておくと、「エラーだけ通知用のサービスにも送る」「保管先を別のサービスに替える」といった変更を、アプリのコードを変えずに収集ツールの設定だけで行えます。

## 振り分けのシナリオ

[generate.py](generate.py) が前回の構造化ログ（structlog）の形式で次の6行を書き出します。

| ログ | 期待する行き先 |
|---|---|
| `cache_miss`（debug） | どこにも送らない |
| `order_created`（info） | Loki |
| `request_finished`（info） | access.jsonl と Loki |
| `user_registered`（info、`email` 付き） | Loki。`email` は `***@example.com` に伏せる |
| `retrying`（warning、他ライブラリのログ） | Loki |
| `payment_failed`（error、トレースバック付き） | errors.jsonl と Loki |

## 結論

| こういうとき | おすすめ |
|---|---|
| 速さとメモリの少なさを重視したい。Kubernetes の各ノードで動かす | Fluent Bit |
| 変換や振り分けのルールが多く、設定をテストしながら育てたい | Vector |

- 振り分け、伏せ字、Loki が止まったあとの再送は、どちらでも実現できました。
- 速さは Fluent Bit が約 5.6 倍で、メモリも約 6 割でした（CPU 1 コアで 100 万行を処理）。
- 設定の行数はほぼ同じでした（Fluent Bit 66 行、Vector 58 行）。ただし Fluent Bit は項目の書き換えに Lua のスクリプトが必要でした。
- Vector には設定の単体テストを書く機能があり、振り分けのルールを変えたときに Docker で全体を動かさなくても確かめられます。
- Fluent Bit の初期設定では、出し先が止まると約 10 秒でログを捨てました。`retry_limit` を変える必要があります（後述）。

## 観点ごとの比較

| 観点 | Fluent Bit | Vector |
|---|---|---|
| 1. 設定の行数 | 66 行（YAML 59 行 + Lua 7 行） | 58 行 |
| 2. 振り分けの書き方 | `rewrite_tag` で正規表現に合うログに別のタグを付け、出力をタグで選ぶ | `route` に条件式を書くと、条件ごとに出口ができる |
| 3. 項目の書き換え（伏せ字） | 標準の部品ではできず、Lua のスクリプトを書く | VRL で `replace()` を1行書く |
| 4. 設定のテスト | 専用の機能はない。実際に動かして出力を確かめる | `vector test` で変換ごとに入力と期待する出力を書ける |
| 5. 速さ（100 万行） | 9.1 秒（約 11 万行/秒）、メモリ最大 140 MiB | 51.6 秒（約 1.9 万行/秒）、メモリ最大 240 MiB |
| 6. 出し先が止まったとき | 初期設定では約 10 秒後に捨てる。設定すれば再送される | 初期設定でも再送される |

### 1. 設定の全体像

Fluent Bit は「入力 → フィルター → 出力」を並べ、どの出力に送るかを「タグ」で選びます。

```yaml
pipeline:
  inputs:
    - name: tail                     # ファイルの末尾を読み続ける
      tag: app
      path: /var/log/app/*.log
      parser: json

  filters:
    - name: grep                     # debug を捨てる
      match: app
      exclude: level ^debug$

    - name: rewrite_tag              # error のログをコピーして errors タグを付ける
      match: app
      rule: $level ^error$ errors true

  outputs:
    - name: file
      match: errors                  # errors タグのログだけを受け取る
      path: /out
      file: errors.jsonl
```

Vector は部品に名前を付け、`inputs:` でどの部品の出力を受け取るかをつなぎます。

```yaml
sources:
  app:
    type: file
    include: ["/var/log/app/*.log"]

transforms:
  parsed:
    type: remap
    inputs: [app]
    source: . = parse_json!(string!(.message))

  without_debug:
    type: filter
    inputs: [parsed]
    condition: .level != "debug"

  routed:
    type: route
    inputs: [without_debug]
    route:
      errors: .level == "error"
      access: .event == "request_finished"

sinks:
  errors_file:
    type: file
    inputs: [routed.errors]          # route の errors 出口につなぐ
    path: /out/errors.jsonl
    encoding:
      codec: json
```

設定の全体は [fluent-bit/](fluent-bit/) と [vector/](vector/) にあります。

### 2. 振り分けの書き方

Fluent Bit の `rewrite_tag` は `$level ^error$ errors true` のように「項目、正規表現、新しいタグ、元のログを残すか」の4つを空白で区切って書きます。最後を `true` にすると、元のログ（`app` タグ）も残るので、Loki への保管と errors.jsonl の両方に届きます。

Vector の `route` は条件ごとに `routed.errors` や `routed.access` という出口ができます。条件は VRL の式なので、`.status >= 500` のような数値の比較や `&&` での組み合わせも書けます。

### 3. 項目の書き換え（伏せ字）

`email` の `@` より前を `***` に置き換えます。

Fluent Bit には正規表現で値を置き換える標準のフィルターがないので、Lua で書きました（[mask.lua](fluent-bit/mask.lua)）。

```lua
function mask_email(tag, timestamp, record)
  if type(record["email"]) ~= "string" then
    return 0, timestamp, record
  end
  record["email"] = string.gsub(record["email"], "^[^@]+", "***")
  return 2, timestamp, record
end
```

戻り値の最初の数字は、`0` が「変更なし」、`2` が「ログを変更したが時刻はそのまま」という意味です。

Vector は VRL で書きます。

```yaml
masked:
  type: remap
  inputs: [without_debug]
  source: |
    if is_string(.email) {
      .email = replace(string!(.email), r'^[^@]+', "***")
    }
```

### 4. 設定のテスト

Vector は変換の部品に入力を入れ、出力が条件を満たすかを確かめるテストを YAML で書けます（[vector/tests.yaml](vector/tests.yaml)）。

```yaml
tests:
  - name: メールアドレスの @ より前を伏せる
    inputs:
      - insert_at: masked
        type: log
        log_fields:
          email: taro.yamada@example.com
    outputs:
      - extract_from: masked
        conditions:
          - type: vrl
            source: assert_eq!(.email, "***@example.com")
```

```bash
docker run --rm -v ./routing/vector:/etc/vector:ro timberio/vector:0.64.0-debian \
  test /etc/vector/pipeline.yaml /etc/vector/sinks-files.yaml /etc/vector/sinks-loki.yaml /etc/vector/tests.yaml
```

期待する値をわざと変えて実行すると、そのテストだけ `failed` になることも確かめました。

Fluent Bit にはこのような機能がないので、両方のツールを Docker Compose で起動し、実際に出力されたファイルと Loki の中身を pytest で確かめています（[tests/test_routing.py](../tests/test_routing.py)）。このテストは Vector にも同じものを流しています。

### 5. 速さ

[bench.py](bench.py) で、120 万行（223 MiB）のログファイルを先に用意し、各ツールを CPU 1 コアに制限して起動して、すべての行が出力ファイルに届くまでの時間を測りました。出し先はすべてファイルにしています。Loki に送ると Loki の取り込みの速さが結果に混ざるためです。

| ツール | かかった時間 (秒) | 1秒あたりの行数 | 最大メモリ (MiB) | 平均 CPU (%) |
|---|---:|---:|---:|---:|
| Fluent Bit | 9.1 | 109,531 | 140 | 74 |
| Vector | 51.6 | 19,382 | 240 | 100 |

Vector は CPU を 100% 使い切っており、CPU の速さで頭打ちになっていました。Fluent Bit は CPU に余裕を残して約 5.6 倍の速さで処理しました。

ただし1秒あたり 2 万行は、1台のサーバーのアプリが出すログとしてはかなり多い量です。多くの場合はどちらでも足ります。ログがとても多い環境や、各ノードで動かすために使えるメモリが少ない環境では、この差が問題になります。

メモリと CPU は `docker stats` で約 1 秒ごとに取った値なので、おおまかな目安です。

### 6. 出し先が止まったとき

Loki を止めた状態でログを書き、あとで Loki を起動し直して、止まっていたあいだのログが届くかを確かめました。

| 設定 | Fluent Bit | Vector |
|---|---|---|
| 初期設定のまま（40 秒止める） | 届かなかった（0 / 5 行） | 届いた（5 / 5 行） |
| このリポジトリの設定（10 秒止める） | 届いた | 届いた |

Fluent Bit は送信に失敗したログを再送する回数（`retry_limit`）の初期値が 1 回です。Loki が止まって 1 回目の送信に失敗したあと、10 秒後の再送も失敗し、そのログを捨てていました。ログには次の行が出ます。

```text
[error] [engine] chunk '1-1797437879.953284414.flb' cannot be retried
```

このリポジトリでは `retry_limit: no_limits`（無制限に再送する）にし、さらに `storage.type: filesystem` で、送れていないログをディスクに置くようにしています。こうすると Fluent Bit が再起動しても送れていないログが残ります。

Vector は初期設定でも再送を続けます。このリポジトリでは `buffer.type: disk` を付けて、Fluent Bit と同じく送れていないログをディスクに置くようにしています。

## そのほかに気づいたこと

- Fluent Bit の `tail` は起動したあとに新しくできたファイルを見つけるのに初期設定で最大 60 秒かかります（`refresh_interval` の初期値が 60 秒）。テストでは 1 秒にしています。
- Fluent Bit の Loki 出力はラベルに使った項目（`service` と `level`）をログの本文から取り除きます。Vector は本文にも残します。
- どちらのツールも、`level` が `warning` のログを Loki が `warn` と解釈し、`detected_level` という項目を自動で付けました。

## AWS で動かす場合

この検証は手元の Docker で行いましたが、AWS では同じことを2つのやり方で組めます。この節は AWS のドキュメントと公開されている検証記事をもとにまとめたもので、AWS 上では動かしていません（2026 年 12 月時点の情報）。そのかわり、AWS が 2026 年 11 月に公開した AWS Emulator を手元で動かして、CloudWatch Logs でのログの取り出しと伏せ字を確かめました（[AWS Emulator で確かめたこと](#aws-emulator-で確かめたこと)）。

| やり方 | 振り分け | 伏せ字 | 向いている場合 |
|---|---|---|---|
| Fluent Bit を自分で動かす（ECS の FireLens、EKS） | この検証の Fluent Bit の設定をほぼそのまま使える | この検証の Lua をそのまま使える | ログが多い、送る前に捨てて料金を抑えたい |
| CloudWatch Logs に入れてから処理する | CloudWatch pipelines | CloudWatch Logs のデータ保護ポリシー | ログが少なく、収集ツールの運用をしたくない |

### Fluent Bit を自分で動かす

ECS では FireLens という仕組みで、AWS が用意している Fluent Bit のイメージ（aws-for-fluent-bit）をアプリのコンテナの隣で動かします。EKS では Fluent Bit を各ノードで動かします。この検証の `pipeline.yaml` と `mask.lua` を使い、出力だけを Loki から CloudWatch Logs、Amazon Data Firehose、S3 などに替えます。

この形では debug ログのように要らないログを AWS に送る前に捨てられます。CloudWatch Logs はログを取り込んだ量に料金がかかるので、ログが多いほど料金の差が大きくなります。

### CloudWatch pipelines で振り分ける

CloudWatch pipelines は CloudWatch Logs に入ったログを変換し、条件ごとに別のロググループへ送る機能です。この検証の振り分けに当てはめると次のようになります。

| この検証で行ったこと | CloudWatch pipelines での対応 |
|---|---|
| JSON として読む | `parse_json` プロセッサ |
| `level` が error のログを errors へ | 出し先（sink）に `when` で条件を書く。例: `level == "error"` |
| 条件に合わないログを保管用へ | `is_default: true` を付けた出し先 |
| 文字列を正規表現で置き換える | `substitute_string` プロセッサ |
| debug ログを捨てる | Drop Events プロセッサ。ただし外部サービスからログを集めるときだけ使える |

この検証との違いが3つあります。

1. 出し先は上から順に条件を調べ、最初に合った1か所だけに送られます。この検証のように error のログを errors.jsonl と保管用の両方に送るコピーはできず、振り分けたログは元のロググループには残りません。
2. 1つのパイプラインに置ける出し先は 10 個までで、出し先は CloudWatch Logs のロググループです。
3. CloudWatch Logs に入ったログを処理するので、取り込みの料金はすでにかかっています。パイプライン自体に追加の料金はありませんが、debug ログを捨てても取り込みの料金は減りません。

公開されている検証記事では、振り分け先に届いたログの時刻が、元のログの時刻ではなくパイプラインが処理した時刻になったと報告されています。ログの本文に `time` を入れておくと、元の時刻で検索できます。この検証のログは structlog で `time` を入れているので、その形のまま使えます。

### データ保護ポリシーで伏せ字にする

CloudWatch Logs には取り込んだログからメールアドレスやクレジットカード番号などを見つけて自動で伏せる「データ保護ポリシー」があります。この検証の `mask.lua` や Vector の `replace()` のように自分で正規表現を書く必要はなく、AWS が用意した識別子（メールアドレスなら `EmailAddress`）を指定します。

```json
{
  "Name": "mask-email",
  "Version": "2021-06-01",
  "Statement": [
    {
      "Sid": "audit",
      "DataIdentifier": ["arn:aws:dataprotection::aws:data-identifier/EmailAddress"],
      "Operation": { "Audit": { "FindingsDestination": {} } }
    },
    {
      "Sid": "redact",
      "DataIdentifier": ["arn:aws:dataprotection::aws:data-identifier/EmailAddress"],
      "Operation": { "Deidentify": { "MaskConfig": {} } }
    }
  ]
}
```

```bash
aws logs put-data-protection-policy \
  --log-group-identifier "/app/orders" \
  --policy-document file://data-protection-policy.json
```

この検証の伏せ字との違いは次のとおりです。

- ログ自体は伏せずに保存し、画面や Logs Insights、サブスクリプションフィルターで読み出すときに伏せて表示します。`logs:Unmask` の権限を持つ人だけが元の値を見られます。この検証の伏せ字は送る前に値を書き換えるので、元の値はどこにも残りません。
- ポリシーを設定する前に取り込んだログは伏せられません。
- 1つ目の `Audit` で、見つかった件数を `LogEventsWithFindings` というメトリクスで確かめられます。アラームを付けると「個人情報がログに出始めた」ことに気づけます。
- ロググループごとにもアカウント全体にも設定できます。

### AWS Emulator で確かめたこと

[AWS Emulator](https://github.com/aws/aws-emulator) は、AWS の API をまねして手元で動くプログラムです。AWS のアカウントがなくても、SDK の呼び出しを受け付けます。この検証と同じ6行のログ（`generate.py` が書いたもの）を CloudWatch Logs に入れて、次のことを確かめました（[tests/test_cloudwatch.py](../tests/test_cloudwatch.py)、5本すべて通過）。

| 確かめたこと | 結果 |
|---|---|
| `{ $.level = "error" }` の条件で、errors.jsonl と同じログを取り出す | `payment_failed` の1行だけが取れた |
| Logs Insights で `level` ごとに数える | debug 1、info 3、warning 1、error 1 |
| error のログを数えるメトリクスフィルター | 6行のうち6行目だけに合った |
| データ保護ポリシーでメールアドレスを伏せる | 読み出すとメールアドレス全体が `*` になった。Logs Insights の結果も伏せられた |
| `unmask` を付けて読む | 元のメールアドレスが返った。伏せるのは読み出すときだけで、元の値は保存されている |
| ポリシーを付ける前に入れたログ | 伏せられなかった |
| CloudWatch pipelines の `substitute_string` で伏せる | `***@example.com` になり、`mask.lua` と同じ結果になった |

データ保護ポリシーの伏せ方は、この検証の `mask.lua` と違いました。`mask.lua` は `***@example.com` のようにドメインを残しますが、データ保護ポリシーは値全体を伏せます。どのドメインの利用者か分かればよいときは、CloudWatch pipelines の `substitute_string` か、送る前に Fluent Bit で伏せる方が向いています。

一方で、CloudWatch pipelines はエミュレーターではまだ一部しか試せませんでした。

- サンプルのログを処理させる `TestTelemetryPipeline` は動きます。上の伏せ字はこれで確かめました。
- パイプラインを作ると状態は `ACTIVE` になりますが、ロググループに入ったログが実際にパイプラインを流れることはありません。
- 設定を調べる `ValidateTelemetryPipelineConfiguration` は、出し先を2つ以上書くと「1つまで」と断り、`substitute_string` を知らないプロセッサとして扱いました。本物の AWS は出し先を 10 個まで置けるので、ここはエミュレーターが AWS と違うところです。

そのため、error のログを別のロググループへ送る「振り分け」そのものは、エミュレーターでは確かめられませんでした。

### 参考にした資料

- [CloudWatch pipelines（AWS ドキュメント）](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/cloudwatch-pipelines.html)
- [CloudWatch pipelines の文字列プロセッサ](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/string-processors.html)
- [CloudWatch pipelines の drop と条件付き処理の追加（2026 年 4 月）](https://aws.amazon.com/about-aws/whats-new/2026/04/amazon-cloudwatch-pipelines-conditional/)
- [CloudWatch pipelines の条件付きルーティングを試した記事（クラスメソッド）](https://dev.classmethod.jp/en/articles/cloudwatch-pipelines-conditional-log-routing/)
- [データ保護ポリシーで機密データを伏せる](https://docs.aws.amazon.com/AmazonCloudWatch/latest/logs/mask-sensitive-log-data.html)
- [データ保護ポリシーの作り方](https://docs.aws.amazon.com/AmazonCloudWatch/latest/logs/mask-sensitive-log-data-start.html)
- [データ保護で使える識別子の一覧](https://docs.aws.amazon.com/AmazonCloudWatch/latest/logs/CWL-managed-data-identifiers.html)
- [AWS Emulator のドキュメント](https://docs.aws.amazon.com/emulator/latest/userguide/what-is-service.html)

## 試し方

Docker と [uv](https://docs.astral.sh/uv/) を使います。

```bash
cd routing
mkdir -p var/log out/fluent-bit out/vector
docker compose up -d

# ログを書き出す
uv run python generate.py --out var/log/app.log

# 振り分けの結果を見る
cat out/fluent-bit/errors.jsonl out/vector/errors.jsonl
curl -sG localhost:3100/loki/api/v1/query_range --data-urlencode 'query={service="orders"}'

docker compose down -v
```

テストとベンチマークはリポジトリの一番上で実行します。

```bash
ROUTING_E2E=1 uv run pytest tests/test_routing.py -v   # 2つのツールに同じテストを流す（約 2 分）
uv run python routing/bench.py                         # 速さを測る
```

CloudWatch Logs のテストは、[AWS Emulator](https://docs.aws.amazon.com/emulator/latest/userguide/getting-started.html) を起動してから動かします。Linux はパッケージ、Mac と Windows は Docker で動かせます。

```bash
aws-emulator   # 別のターミナルで起動する（https://127.0.0.1:9297）

# 接続先をエミュレーターに切り替えてから、テストを流す
. routing/aws-emulator-env.sh && CLOUDWATCH_E2E=1 uv run pytest tests/test_cloudwatch.py -v
```

## ファイル構成

```text
routing/
  compose.yaml              Loki、Fluent Bit、Vector を起動する
  generate.py               検証用のログを書き出す
  bench.py                  速さを測る
  aws-emulator-env.sh       AWS SDK の接続先を AWS Emulator に切り替える環境変数
  fluent-bit/
    fluent-bit.yaml         pipeline.yaml と output-loki.yaml を読み込む入口
    pipeline.yaml           入力、フィルター、ファイルへの出力
    output-loki.yaml        Loki への出力
    output-bench.yaml       速さを測るときの出力（Loki の代わりにファイル）
    bench.yaml              速さを測るときの入口
    parsers.yaml            JSON の読み方
    mask.lua                メールアドレスを伏せる
  vector/
    pipeline.yaml           入力と変換
    sinks-files.yaml        ファイルへの出力
    sinks-loki.yaml         Loki への出力
    sinks-bench.yaml        速さを測るときの出力
    tests.yaml              設定の単体テスト
```
