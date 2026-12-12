#!/usr/bin/env bash
set -euo pipefail

fail() { printf 'KNX Editor: %s\n' "$*" >&2; exit 1; }
[[ "$EUID" == 0 && $# == 1 ]] || fail 'expected one editor action as root'
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
source "$SCRIPT_DIR/common.sh"

case "$1" in
    perform-install)
        export KNXOH_EDITOR_INSTALL_MISSING_ONLY=1 DEBIAN_FRONTEND=noninteractive
        if [[ -x /boot/dietpi/dietpi-software ]]; then
            exec /bin/bash "$SCRIPT_DIR/manage.sh" install --with-dependencies
        fi
        exec /bin/bash "$SCRIPT_DIR/manage.sh" install
        ;;
    journal)
        for unit in "${EDITOR_UNITS[@]}" "$EDITOR_INSTALL_UNIT"; do check_editor_unit "$unit"; done
        exec journalctl --no-pager --quiet --lines=100 --output=short-iso \
            --unit="${EDITOR_UNITS[0]}" --unit="${EDITOR_UNITS[1]}" --unit="$EDITOR_INSTALL_UNIT"
        ;;
    install|start|stop|restart|enable|disable) ;;
    *) fail 'unsupported editor action' ;;
esac

source "$SCRIPT_DIR/../maintenance_lock.sh"
acquire_maintenance_shared_lock || fail 'complete generator setup, or retry after maintenance'

if [[ "$1" == install ]]; then
    check_editor_unit "$EDITOR_INSTALL_UNIT"
    [[ -f "/etc/systemd/system/$EDITOR_INSTALL_UNIT" ]] || fail 'run the installer permission migration first'
    for unit in "${EDITOR_UNITS[@]}"; do check_editor_unit "$unit"; done
    exec systemctl start --no-block "$EDITOR_INSTALL_UNIT"
fi

lock_editor
for unit in "${EDITOR_UNITS[@]}"; do
    check_editor_unit "$unit"
    [[ -f "/etc/systemd/system/$unit" ]] || fail 'editor services are not installed'
done

case "$1" in
    start|restart|enable)
        grep -Eq '^KNXOH_EDITOR_ORIGIN=.+$' "$EDITOR_CONFIG/gateway.env" || \
            fail 'set the HTTPS origin in /etc/knxoh-editor/gateway.env first'
        ;;
esac
exec systemctl "$1" "${EDITOR_UNITS[@]}"
