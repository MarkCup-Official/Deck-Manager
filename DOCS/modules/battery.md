# 电池与 UPS 模块

电池模块以独立 systemd 系统服务运行。它读取 sysfs 的电池和外电状态，查找名为 `steamdeck_hwmon` 的驱动接口并按设置核对充电上限。关机决策和倒计时由电池模块执行，主程序重启期间也保持有效。

## 限充

使用 `limit_enabled` 启用持久 65% 上限。模块重启或驱动稍后出现时会核对回读，值有偏差才写入。禁用后恢复首次启用时记录的驱动值。接口缺失或写入失败时报告原因，同时继续读取电池和执行 UPS。测试模式可写入模拟硬件，真实 sysfs 上的写入和真正关机均需正常运行模式。

初次实机验证使用 Steam Deck LCD（Jupiter）、内核 `7.0.0-44-generic` 和 `steamdeck-dkms 6.8.12-valve2+2`。验证脚本将 `max_battery_charge_level` 从 `0` 写为 `65` 并读回，随后恢复 `0`。UPower 的标准限充检测与此接口独立。物理停充需把电池用到低于 65% 后恢复外电，观察目标附近的电量和充电电流。

## 低电量关机

- `shutdown_threshold` 默认 **15%**，范围 5–60%。
- `shutdown_timeout_seconds` 默认最多 **60 秒**，范围 1–300 秒。从预告开始计时。
- 使用电池且达到阈值时，记录事件和在线的确认者名单，广播预告。预告后恢复外电仍继续这一轮。
- 本轮全部确认时提前正常关机。名单为空时广播后即可关机。确认者中途掉线时等到截止时间；届时即使仍有未确认者也请求系统正常关机。
- 截止时间和确认进度保存在电池模块的状态目录。模块重启后恢复同一事件。重新开机进入新一轮电池监控。
- 较低阈值和较长等待时间的组合需留出实际的落盘余量。这台 Deck 的 UPower 还配置有 2% 时触发混合睡眠。

## 本机订阅接口

系统 D-Bus 服务和接口均为 `io.local.DeckManager.Battery`，路径为 `/io/local/DeckManager/Battery`。

| 成员 | 签名 | 含义 |
| --- | --- | --- |
| `ShutdownPending` | 信号 `s` | JSON 含 `id`、`reason`、Unix 秒 `deadline`、`requested`、`waiting_for`。用 `id` 去重。 |
| `GetShutdown` | 返回 `s` | 当前事件 JSON，或 `null`。订阅后可先读一次以补齐已经广播的事件。 |
| `Register` | 参数 `s` | 用非空可读名称登记需要收尾的持续连接。 |
| `Acknowledge` | 参数 `s` | 用登记时的同一条 D-Bus 连接确认本轮事件 ID。 |

程序先订阅信号，再登记需要确认的长期连接。收到预告后完成收尾，然后确认事件 ID。UPS 由 D-Bus 连接身份辨认参与者。观察者可以只订阅信号，以查看事件但不延长等待时间。临时执行一次 `busctl call Register` 后命令退出，连接也随即离线。

```sh
busctl --system monitor io.local.DeckManager.Battery
```
