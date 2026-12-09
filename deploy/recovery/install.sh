#!/bin/sh
set -eu
src=$(dirname "$0")
units=/etc/systemd/system
install -d -m 0755 /usr/local/libexec "$units/fleet-worker-gateway.service.d"
install -d -m 0700 /etc/fleet-gateway-recovery
install -m 0755 "$src/check.py" /usr/local/libexec/fleet-gateway-check.py
for ext in service timer; do
    install -m 0644 "$src/fleet-gateway-check@local.$ext" "$units/fleet-gateway-check@local.$ext"
done
install -m 0644 "$src/gateway.conf" "$units/fleet-worker-gateway.service.d/80-recovery.conf"
systemctl daemon-reload
systemctl enable fleet-worker-gateway.service
systemctl enable --now fleet-gateway-check@local.timer
systemctl start fleet-gateway-check@local.service
