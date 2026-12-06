<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Nya-Foundation/nacho/main/assets/brand/logo-horizontal-dark.svg">
  <img src="https://raw.githubusercontent.com/Nya-Foundation/nacho/main/assets/brand/logo-horizontal-light.svg" alt="Nacho" width="300">
</picture>

**Python のための動的な設定管理。**<br>
ローカルファイルを扱うライブラリであり、稼働中のサービスへ変更を届けるサーバーでもあります。

[English](https://github.com/Nya-Foundation/nacho/blob/main/README.md) ·
[中文](https://github.com/Nya-Foundation/nacho/blob/main/README_zh.md) ·
[日本語](https://github.com/Nya-Foundation/nacho/blob/main/README_ja.md)

[![PyPI](https://img.shields.io/pypi/v/nacho-python.svg)](https://pypi.org/project/nacho-python/)
[![Python](https://img.shields.io/pypi/pyversions/nacho-python.svg)](https://pypi.org/project/nacho-python/)
[![Coverage](https://codecov.io/gh/nya-foundation/nacho/branch/main/graph/badge.svg)](https://codecov.io/gh/nya-foundation/nacho)
[![License](https://img.shields.io/github/license/nya-foundation/nacho.svg)](https://github.com/Nya-Foundation/nacho/blob/main/LICENSE)

</div>

Nacho は設定を、検証され、バージョン管理されたデータとして扱います。ライブラリとしてローカルファイルを読み書きすることも、サーバーを立てて、接続中のすべてのサービスに変更を即座に届けることもできます。再デプロイも再起動も必要ありません。

- **検証。** すべての書き込みは、保存される前に JSON Schema で検証されます。独自のルールも追加できます。
- **ライブ。** サービスは WebSocket で変更を購読し、イベントハンドラーで反応します。
- **バージョン管理。** すべてのリビジョンが保持され、確認、比較、復元ができます。
- **並行書き込みに安全。** リビジョンを確認する書き込みにより、更新の消失は明示的な競合として検出されます。
- **フォーマット非依存。** JSON、YAML、TOML は、ファイル、API ペイロード、エディターのどこでも相互に使えます。
- **自己完結。** サーバーには REST API、CLI、ビルド不要の単一ファイル Web UI が含まれます。

## インストール

```bash
pip install nacho-python            # ライブラリ: ローカルファイルとインメモリ設定
pip install "nacho-python[schema]"  # + JSON Schema 検証
pip install "nacho-python[server]"  # + 設定サーバーと Web UI
pip install "nacho-python[remote]"  # + 設定サーバーのクライアント
```

Python 3.11 以降が必要です。コンテナイメージは `k3scat/nacho` と `ghcr.io/nya-foundation/nacho` で公開しています。

## ライブラリとして使う

```python
from nacho import Nacho

config = Nacho("config.yaml", schema="schema.json", events=True)

port = config.get_int("server.port", default=8000)


@config.on_change("features.*")
def on_flag_change(path, new_value, **_):
    print(f"{path} is now {new_value}")


config.set("features.beta", True)  # 検証後、on_flag_change が呼ばれる
config.save()
```

## サーバーを起動する

```bash
nacho server --config config.yaml --schema schema.json --api-key "$NACHO_KEY"
```

サーバーは `http://127.0.0.1:8000` で待ち受け、REST API、`/ui` の Web UI、`/docs` の対話型 API ドキュメントを提供します。

## サービスを接続する

ファイルを `RemoteStorageBackend` に置き換えるだけです。残りのコードはそのままで、誰かがサーバー上の設定を変更するとハンドラーが呼ばれます。

```python
from nacho import Nacho, RemoteStorageBackend

config = Nacho(
    storage=RemoteStorageBackend(
        url="http://127.0.0.1:8000",
        app_name="my-service",
        api_key="...",
        watch=True,
    ),
    events=True,
)
```

## ドキュメント

リファレンスは英語で提供しています。

| ガイド | 内容 |
|---|---|
| [Library](https://github.com/Nya-Foundation/nacho/blob/main/docs/library.md) | 読み書き、トランザクション、検証、イベント、環境変数による上書き |
| [Remote client](https://github.com/Nya-Foundation/nacho/blob/main/docs/remote-client.md) | サービスからサーバーへの接続、競合、再接続 |
| [Server](https://github.com/Nya-Foundation/nacho/blob/main/docs/server.md) | サーバーの実行と組み込み、Web UI、認証、Docker |
| [REST API](https://github.com/Nya-Foundation/nacho/blob/main/docs/rest-api.md) | エンドポイント、ペイロード、リビジョン、履歴、WebSocket ストリーム |
| [CLI](https://github.com/Nya-Foundation/nacho/blob/main/docs/cli.md) | すべての `nacho` コマンドと終了コード |

## プロジェクトの状況

Nacho は機能的に完成しており、現在はメンテナンスモードです。バグ修正、セキュリティ修正、依存関係の更新のみを行い、新機能の追加は予定していません。公開 API（`Nacho` クラス、ストレージバックエンド、REST API、CLI）はセマンティックバージョニングに従い、安定しています。

## コントリビュート

[CONTRIBUTING.md](https://github.com/Nya-Foundation/nacho/blob/main/CONTRIBUTING.md) をご覧ください。質問やバグ報告は [Issue トラッカー](https://github.com/Nya-Foundation/nacho/issues) へお寄せください。

## ライセンス

[MIT](https://github.com/Nya-Foundation/nacho/blob/main/LICENSE)
