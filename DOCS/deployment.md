# 安装、验收与回退

适用环境为 Ubuntu、systemd 和 GNOME Wayland。运行时使用系统 Python、PyGObject 和 PipeWire 的 `pw-dump`。限充要求 Steam Deck 驱动已提供 `steamdeck_hwmon` 的 `max_battery_charge_level`。Ubuntu 缺少该接口时，电池监控和 UPS 仍可运行。

## 安装与屏幕切换

以下命令从仓库根目录执行，将示例网段替换为 Deck 所在的实际网段。

```sh
sudo bash deploy/install.sh 192.168.1.0/24
bash deploy/switch-screen.sh
deckctl set battery '{"limit_enabled":true}'
deckctl status
```

首次安装用管理员权限安装代码与系统单元。安装脚本会等待网页 API 可响应后输出初始状态。屏幕迁移应在 GNOME 登录后的终端执行，脚本会导入已有策略，在新进程应用配置后关闭旧单元的自动启动，并在未通过启动检查时恢复旧单元。可以在浏览器打开 `http://DECK_LAN_IP:8765`，MCP 地址为 `http://DECK_LAN_IP:8766/mcp`。局域网存在额外防火墙规则时，按该网段开放两个 TCP 端口。

升级时使用同一网段重新执行安装脚本，再以桌面用户重启屏幕模块。安装路径 `/opt/deck-manager` 属于 root。状态保存在 `/var/lib/deck-manager` 与 `/var/lib/deck-manager-battery`。网络设置位于 `/etc/deck-manager/network.conf`。

## 验收

1. 用模拟电池和隔离 D-Bus 执行 `dbus-run-session -- /usr/bin/python3 -m unittest discover -s tests -v`。
2. 在真实 GNOME 会话验证闲置熄屏、实体电源键唤醒、时段切换、UU 串流结束后背光恢复。
3. 在三种客户端读取同一个限充目标和驱动回读。启动后核对为 65%；等电池低于目标时再接外部电源，记录实际停充行为。
4. 先用模拟测试覆盖断电、来电、确认、超时和服务重启，再安排维护窗口实测断电切换及正常关机。
5. 日志命令如下。

```sh
journalctl -u deck-manager -u deck-manager-battery -u deck-manager-mcp -n 80
journalctl --user -u deck-manager-screen -n 80
```

## 回退

先恢复原充电上限，确认电池模块已应用禁用后的设定。再停用系统服务。要恢复原屏幕实现可运行以下命令。

```sh
deckctl set battery '{"limit_enabled":false}'
deckctl status battery
systemctl --user disable --now deck-manager-screen.timer deck-manager-screen.service
systemctl --user enable --now display-schedule.service display-schedule.timer
sudo systemctl disable --now deck-manager-mcp.service deck-manager.service deck-manager-battery.service
```
