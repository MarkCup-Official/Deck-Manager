#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
if (( EUID != 0 )); then
    echo "Run with sudo from the Deck's terminal." >&2
    exit 1
fi
owner=${SUDO_USER:-}
network=${1:-}
if [[ ! "$owner" =~ ^[a-z_][a-z0-9_-]*$ || "$owner" == root || -z "$network" ]]; then
    echo 'Usage: sudo bash deploy/install.sh LAN_CIDR' >&2
    exit 2
fi
/usr/bin/python3 -c 'import ipaddress, sys; from gi.repository import Gio; net = ipaddress.IPv4Network(sys.argv[1]); assert net.prefixlen > 0' "$network"
test -x /usr/bin/pw-dump
install -d -m 0755 /opt/deck-manager/deck_manager/web /etc/deck-manager
install -m 0644 deck_manager/*.py /opt/deck-manager/deck_manager/
install -m 0644 deck_manager/web/* /opt/deck-manager/deck_manager/web/
install -m 0755 deploy/deckctl /usr/local/bin/deckctl
for unit in deck-manager deck-manager-mcp; do
    sed "s/@USER@/$owner/g" "deploy/$unit.service.in" > "/etc/systemd/system/$unit.service"
done
install -m 0644 deploy/deck-manager-battery.service /etc/systemd/system/
install -m 0644 deploy/deck-manager-screen.service deploy/deck-manager-screen.timer \
    deploy/deck-manager-screen-refresh.service /etc/systemd/user/
sed "s/@USER@/$owner/g" deploy/io.local.DeckManager.Battery.conf.in > /etc/dbus-1/system.d/io.local.DeckManager.Battery.conf
sed "s/@USER@/$owner/g" deploy/49-deck-manager.rules.in > /etc/polkit-1/rules.d/49-deck-manager.rules
printf 'DECK_BIND=0.0.0.0\nDECK_NETWORKS=%s\nDECK_HOSTS=%s\n' "$network" "$(hostname)" >/etc/deck-manager/network.conf
systemctl daemon-reload
busctl --system call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus ReloadConfig
systemctl enable deck-manager.service deck-manager-mcp.service deck-manager-battery.service
systemctl restart deck-manager-battery.service deck-manager.service deck-manager-mcp.service
for attempt in {1..20}; do
    if status=$(deckctl status 2>/dev/null); then
        printf '%s\n' "$status"
        exit 0
    fi
    sleep 0.25
done
echo 'The dashboard did not start. Check journalctl -u deck-manager.service.' >&2
exit 1
