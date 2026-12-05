# 屏幕模块

屏幕模块沿用原显示计划的 GNOME Mutter、PipeWire 和 logind 实现。它在 GNOME 用户会话内运行，继续提供用户 D-Bus 上的 `io.local.DisplaySchedule.Wake`，原 GNOME 实体电源键绑定可以沿用。

| 设置 | 行为 |
| --- | --- |
| `timezone` | IANA 时区，默认 `Asia/Shanghai`。 |
| `day_start`、`night_start` | 每天两个起点，格式为 `HH:MM`，时间必须不同。 |
| `day_mode`、`night_mode` | `idle` 闲置熄屏，`on` 常亮，`off` 熄屏并允许按键临时唤醒。 |
| `idle_timeout_seconds`、`button_wake_seconds` | 闲置与临时亮屏时长，默认均为 60 秒。 |
| `remote_blank` | 检测 UU 的 PipeWire 串流，串流时保持画面输出并熄灭内置背光，结束后恢复背光和原策略。 |

旧配置是 TOML。切换脚本会通过 API 导入旧配置，依次停用旧定时器、服务和刷新链，再启动新单元。新模块保留时钟改变后的刷新以及停止时的背光恢复。新进程在运行时取得原 D-Bus 名称，切换脚本以实际响应和生效版本做启动检查。若旧版安装单元仍在 systemd 中声明该名称，切换脚本会安装新版用户级单元，以便保留原单元用于回退。全局单元升级到相同版本后，再执行一次切换脚本即可清理与全局单元一致的用户级副本。GNOME 尚未启动时，主程序显示等待会话，设置可先保存。GNOME 已可用但屏幕进程未响应时，面板报告模块离线。

实体按键、锁屏后的唤醒、跨日计划以及真实 UU 串流需在实际桌面会话完成验收。
