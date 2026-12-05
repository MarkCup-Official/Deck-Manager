# 网页、API、CLI 与 MCP

网页与 API 监听 8765，MCP Streamable HTTP 监听 8766。安装时设置允许访问的 IPv4 网段和主机名。获准网络中的设备可以读写设置，无需账号或令牌。HTTP 仅接收配置网段和本机的连接，并检查 Host 与浏览器 Origin。模块进程启停接口仅接受回环连接。

## HTTP API

请求体为 JSON。设置更新只需传要改动的字段。返回的 `revision` 表示已保存设置，`applied_revision` 表示进程报告的应用版本。应同时检查模块健康和领域状态。配置错误返回 400，模块调用失败返回 503。

| 请求 | 功能 |
| --- | --- |
| `GET /api/v1/status` | 设备型号、主机名和模块状态。 |
| `GET /api/v1/modules/{screen,battery}` | 单个模块及其设置。 |
| `PATCH /api/v1/modules/{screen,battery}/settings` | 修改部分设置。 |
| `POST /api/v1/modules/screen/actions/wake` | 临时亮屏。请求体使用 `{}`。 |
| `POST /api/v1/modules/{screen,battery}/lifecycle` | 本机启停进程。请求体如 `{"action":"restart"}`。 |

```sh
curl http://127.0.0.1:8765/api/v1/status
curl -X PATCH http://127.0.0.1:8765/api/v1/modules/battery/settings \
  -H 'Content-Type: application/json' -d '{"limit_enabled":true}'
```

## CLI

```sh
deckctl status
deckctl status battery
deckctl set battery '{"limit_enabled":true,"shutdown_threshold":15}'
deckctl set screen '{"idle_timeout_seconds":80}'
deckctl wake
deckctl lifecycle screen restart
```

用 `--url http://DECK_LAN_IP:8765` 或 `DECK_API_URL` 连接其他实例。CLI 将 JSON 输出到 stdout，错误输出到 stderr 并以非零状态退出。从源码调用时，用 `python3 -m deck_manager.client` 替代 `deckctl`。

## MCP

从局域网连接 `http://DECK_LAN_IP:8766/mcp`，传输使用 Streamable HTTP。也可从项目目录以 `python3 -m deck_manager.mcp --stdio --api-url http://DECK_LAN_IP:8765` 启动本地适配器。

| 工具 | 功能 |
| --- | --- |
| `get_deck_status` | 查询总览，或通过 `module` 查询 `screen` 或 `battery`。 |
| `set_battery_settings` | 更改限充开关、关机阈值或最长确认时间。 |
| `set_screen_settings` | 更新屏幕时段、模式、超时、时区及串流选项。 |
| `wake_screen` | 请求屏幕临时亮起。 |
