<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Nya-Foundation/nacho/main/assets/brand/logo-horizontal-dark.svg">
  <img src="https://raw.githubusercontent.com/Nya-Foundation/nacho/main/assets/brand/logo-horizontal-light.svg" alt="Nacho" width="300">
</picture>

**面向 Python 的动态配置。**<br>
既是管理本地文件的库，也是把变更实时推送给运行中服务的服务器。

[English](https://github.com/Nya-Foundation/nacho/blob/main/README.md) ·
[中文](https://github.com/Nya-Foundation/nacho/blob/main/README_zh.md) ·
[日本語](https://github.com/Nya-Foundation/nacho/blob/main/README_ja.md)

[![PyPI](https://img.shields.io/pypi/v/nacho-python.svg)](https://pypi.org/project/nacho-python/)
[![Python](https://img.shields.io/pypi/pyversions/nacho-python.svg)](https://pypi.org/project/nacho-python/)
[![Coverage](https://codecov.io/gh/nya-foundation/nacho/branch/main/graph/badge.svg)](https://codecov.io/gh/nya-foundation/nacho)
[![License](https://img.shields.io/github/license/nya-foundation/nacho.svg)](https://github.com/Nya-Foundation/nacho/blob/main/LICENSE)

</div>

Nacho 把配置当作经过校验、带版本的数据来管理。你可以把它当作库来读写本地文件，也可以运行它的服务器，让每个已连接的服务在配置变更的瞬间收到更新，无需重新部署，也无需重启。

- **校验。** 每次写入在保存前都要通过 JSON Schema 校验，还可以加上你自己的规则。
- **实时。** 服务通过 WebSocket 订阅变更，并用事件处理函数作出响应。
- **版本化。** 每个修订版本都会保留，可以查看、比较和恢复。
- **并发安全。** 带修订号检查的写入会把丢失更新变成明确的冲突。
- **格式无关。** JSON、YAML 和 TOML 在文件、API 请求体和编辑器中可以互换。
- **自包含。** 服务器自带 REST API、命令行和单文件 Web 界面，无需构建步骤。

## 安装

```bash
pip install nacho-python            # 库：本地文件与内存配置
pip install "nacho-python[schema]"  # + JSON Schema 校验
pip install "nacho-python[server]"  # + 配置服务器与 Web 界面
pip install "nacho-python[remote]"  # + 配置服务器的客户端
```

需要 Python 3.11 或更高版本。容器镜像发布为 `k3scat/nacho` 和 `ghcr.io/nya-foundation/nacho`。

## 作为库使用

```python
from nacho import Nacho

config = Nacho("config.yaml", schema="schema.json", events=True)

port = config.get_int("server.port", default=8000)


@config.on_change("features.*")
def on_flag_change(path, new_value, **_):
    print(f"{path} is now {new_value}")


config.set("features.beta", True)  # 先校验，然后触发 on_flag_change
config.save()
```

## 运行服务器

```bash
nacho server --config config.yaml --schema schema.json --api-key "$NACHO_KEY"
```

服务器监听 `http://127.0.0.1:8000`，提供 REST API、位于 `/ui` 的 Web 界面，以及位于 `/docs` 的交互式 API 文档。

## 连接服务

把文件换成 `RemoteStorageBackend` 即可，其余代码保持不变。此后任何人在服务器上修改配置，处理函数都会被触发。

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

## 文档

参考文档以英文撰写。

| 指南 | 内容 |
|---|---|
| [Library](https://github.com/Nya-Foundation/nacho/blob/main/docs/library.md) | 读写、事务、校验、事件、环境变量覆盖 |
| [Remote client](https://github.com/Nya-Foundation/nacho/blob/main/docs/remote-client.md) | 把服务连接到服务器、冲突处理、重连 |
| [Server](https://github.com/Nya-Foundation/nacho/blob/main/docs/server.md) | 运行与嵌入服务器、Web 界面、认证、Docker |
| [REST API](https://github.com/Nya-Foundation/nacho/blob/main/docs/rest-api.md) | 端点、请求体、修订版本、历史、WebSocket 流 |
| [CLI](https://github.com/Nya-Foundation/nacho/blob/main/docs/cli.md) | 全部 `nacho` 命令及其退出码 |

## 项目状态

Nacho 的功能已经完备，目前处于维护模式：只接受缺陷修复、安全修复和依赖更新，不再计划新增功能。公共 API（`Nacho` 类、存储后端、REST API 和命令行）遵循语义化版本，保持稳定。

## 参与贡献

请参阅 [CONTRIBUTING.md](https://github.com/Nya-Foundation/nacho/blob/main/CONTRIBUTING.md)。问题与缺陷报告请提交到 [issue 跟踪器](https://github.com/Nya-Foundation/nacho/issues)。

## 许可证

[MIT](https://github.com/Nya-Foundation/nacho/blob/main/LICENSE)
