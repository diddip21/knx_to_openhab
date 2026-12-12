#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
POLICY_SOURCE="$SCRIPT_DIR/knxohui.sudoers"
SUDOERS_FILE="/etc/sudoers.d/knxohui"

if [[ "$EUID" -ne 0 ]]; then
    echo "Run this migration as an administrator: sudo bash $SCRIPT_DIR/migrate_sudoers.sh" >&2
    exit 1
fi

TEMP_POLICY="$(mktemp /etc/sudoers.d/.knxohui.XXXXXX)"
BACKUP_POLICY=""
cleanup() {
    rm -f "$TEMP_POLICY"
    if [[ -n "$BACKUP_POLICY" ]]; then
        rm -f "$BACKUP_POLICY"
    fi
}
trap cleanup EXIT

install -o root -g root -m 0440 "$POLICY_SOURCE" "$TEMP_POLICY"
visudo -cf "$TEMP_POLICY"

# Stage privileged editor code from this administrator-run checkout. The Web UI
# and its self-updater can write the application tree but cannot replace these files.
fail() { printf 'KNX Editor permissions: %s\n' "$*" >&2; exit 1; }
source "$SCRIPT_DIR/editor/common.sh"
check_editor_unit "$EDITOR_INSTALL_UNIT"
editor_install_state=$(systemctl show -p ActiveState --value "$EDITOR_INSTALL_UNIT")
case "$editor_install_state" in
    inactive|failed) ;;
    *) fail 'retry the permission migration after the editor installer has finished' ;;
esac
editor_helper_root='/usr/local/libexec/knx_to_openhab'
root_dir "$editor_helper_root"
root_dir "$editor_helper_root/editor"
for item in common.sh control.sh manage.sh dietpi-dependencies.sh container.sh container.py gateway.py \
    knxoh-editor.service knxoh-editor-gateway.service; do
    install -o root -g root -m 0755 -- "$SCRIPT_DIR/editor/$item" "$editor_helper_root/editor/$item"
done
install -o root -g root -m 0755 -- "$SCRIPT_DIR/maintenance_lock.sh" "$editor_helper_root/maintenance_lock.sh"
install -o root -g root -m 0644 -- "$SCRIPT_DIR/editor/$EDITOR_INSTALL_UNIT" "/etc/systemd/system/$EDITOR_INSTALL_UNIT"
systemctl daemon-reload

if [[ -e "$SUDOERS_FILE" ]]; then
    BACKUP_POLICY="$(mktemp /root/knxohui-sudoers.XXXXXX)"
    cp -p "$SUDOERS_FILE" "$BACKUP_POLICY"
fi

mv -f "$TEMP_POLICY" "$SUDOERS_FILE"
if ! visudo -c; then
    if [[ -n "$BACKUP_POLICY" ]]; then
        cp -p "$BACKUP_POLICY" "$SUDOERS_FILE"
    else
        rm -f "$SUDOERS_FILE"
    fi
    echo "Combined sudoers validation failed; the previous policy was restored." >&2
    exit 1
fi

echo "Restricted KNX to openHAB sudoers policy installed and validated."
