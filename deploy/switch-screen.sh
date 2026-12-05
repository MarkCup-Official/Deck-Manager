#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
if (( EUID == 0 )); then
    echo 'Run this as the logged-in desktop user.' >&2
    exit 1
fi
systemctl --user is-active --quiet graphical-session.target
unit_file=/etc/systemd/user/deck-manager-screen.service
test -f "$unit_file"
# Older global units cannot clear BusName= through a drop-in. Override the full fragment.
user_unit="$HOME/.config/systemd/user/deck-manager-screen.service"
if grep -Fxq 'BusName=io.local.DisplaySchedule' "$unit_file" && [[ ! -f "$user_unit" ]]; then
    install -D -m 0644 deploy/deck-manager-screen.service "$user_unit"
elif cmp -s "$unit_file" "$user_unit"; then
    enabled=false
    if systemctl --user is-enabled --quiet deck-manager-screen.service; then enabled=true; fi
    rm -- "$user_unit"
    systemctl --user daemon-reload
    if [[ "$enabled" == true ]]; then systemctl --user reenable deck-manager-screen.service; fi
fi
if systemctl --user is-active --quiet deck-manager-screen.service; then
    echo 'Deck Manager already owns screen control.'
    exit 0
fi
legacy="$HOME/.config/display-schedule/config.toml"
if [[ -f "$legacy" ]]; then
    settings=$(/usr/bin/python3 -c 'import json, sys, tomllib; print(json.dumps(tomllib.load(open(sys.argv[1], "rb"))))' "$legacy")
    deckctl set screen "$settings" >/dev/null
fi
old_units=(display-schedule.timer display-schedule.service)
new_units=(deck-manager-screen.service deck-manager-screen.timer)
previously_active=()
previously_enabled=()
for unit in "${old_units[@]}"; do
    if systemctl --user is-active --quiet "$unit"; then previously_active+=("$unit"); fi
    if systemctl --user is-enabled --quiet "$unit"; then previously_enabled+=("$unit"); fi
done
rollback() {
    status=$?
    trap - EXIT
    if (( status != 0 )); then
        systemctl --user disable --now "${new_units[@]}" || true
        if (( ${#previously_enabled[@]} )); then systemctl --user enable "${previously_enabled[@]}" || true; fi
        if (( ${#previously_active[@]} )); then systemctl --user start "${previously_active[@]}" || true; fi
    fi
    exit "$status"
}
trap rollback EXIT
systemctl --user daemon-reload
for unit in "${old_units[@]}" display-schedule-refresh.service; do
    if systemctl --user is-active --quiet "$unit"; then systemctl --user stop "$unit"; fi
done
systemctl --user enable --now "${new_units[@]}"
for attempt in {1..8}; do
    state=$(deckctl status screen)
    if /usr/bin/python3 -c 'import json, sys; s=json.load(sys.stdin); sys.exit(not (s["health"] == "online" and s["applied_revision"] == s["revision"]))' <<< "$state"; then
        for unit in "${previously_enabled[@]}"; do systemctl --user disable "$unit"; done
        echo 'Deck Manager screen control is active.'
        exit 0
    fi
    sleep 1
done
echo 'Screen module did not apply configuration; restoring legacy service.' >&2
exit 1
