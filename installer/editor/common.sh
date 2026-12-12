#!/usr/bin/env bash

readonly EDITOR_CONFIG='/etc/knxoh-editor'
readonly EDITOR_INSTALL_UNIT='knxoh-editor-install.service'
readonly EDITOR_UNIT_MARKER='# Managed by knx_to_openhab optional editor installer'
readonly -a EDITOR_UNITS=(knxoh-editor.service knxoh-editor-gateway.service)

root_dir() {
    local path="$1"
    [[ ! -L "$path" ]] || fail "unsafe directory: $path"
    if [[ -e "$path" ]]; then
        [[ -d "$path" && "$(stat -c '%u:%a' "$path")" == "0:755" ]] || fail "unsafe directory: $path"
    else
        install -d -o root -g root -m 0755 -- "$path"
    fi
}

lock_editor() {
    root_dir "$EDITOR_CONFIG"
    local lock="$EDITOR_CONFIG/manage.lock"
    [[ ! -L "$lock" && ( ! -e "$lock" || -f "$lock" ) ]] || fail 'unsafe installer lock'
    exec 8>>"$lock"
    flock -n 8 || fail 'another editor action is in progress'
}

check_editor_unit() {
    local unit="$1" unit_file="/etc/systemd/system/$1" fragment drop_ins
    fragment=$(systemctl show -p FragmentPath --value "$unit")
    drop_ins=$(systemctl show -p DropInPaths --value "$unit")
    [[ -z "$drop_ins" && ( -z "$fragment" || "$fragment" == "$unit_file" ) ]] || fail "conflicting unit: $unit"
    if [[ -e "$unit_file" || -L "$unit_file" ]]; then
        [[ -f "$unit_file" && ! -L "$unit_file" && "$(stat -c '%u:%g:%a' "$unit_file")" == '0:0:644' ]] && \
            grep -Fxq -- "$EDITOR_UNIT_MARKER" "$unit_file" || fail "conflicting unit: $unit"
    elif [[ -n "$fragment" ]]; then
        fail "reload systemd; the registered fragment is missing: $unit"
    fi
}
