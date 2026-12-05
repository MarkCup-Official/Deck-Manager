# Deck Manager 文档

| 模块 | 职责 |
| --- | --- |
| [主程序](modules/supervisor.md) | 监督独立进程，保存配置，调度模块并汇总状态。 |
| [网页、API、CLI 与 MCP](modules/interfaces.md) | 从本机和局域网读取状态、修改设置。 |
| [屏幕](modules/screen.md) | 在 GNOME 桌面会话执行屏幕计划、按键唤醒和串流背光控制。 |
| [电池与 UPS](modules/battery.md) | 监控供电、应用 65% 限充，广播关机预告并协调正常关机。 |

[安装、升级、验收与回退](deployment.md)
