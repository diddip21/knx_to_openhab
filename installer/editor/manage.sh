#!/usr/bin/env bash
set -euo pipefail

fail() { printf 'KNX Editor: %s\n' "$*" >&2; exit 1; }
[[ "$EUID" == 0 ]] || fail 'run this command as root'
[[ ( $# == 1 && ( "$1" == install || "$1" == remove ) ) || \
   ( $# == 2 && "$1" == install && "$2" == --with-dependencies ) ]] || \
    fail 'usage: manage.sh install [--with-dependencies] | remove'
[[ "$(uname -s)" == Linux ]] || fail 'Linux with systemd is required'
case "$(uname -m)" in x86_64|aarch64) ;; *) fail 'only Linux amd64 and arm64 are supported' ;; esac
[[ -d /run/systemd/system ]] || fail 'a running systemd system is required'

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
readonly CODE='/usr/local/libexec/knxoh-editor'
readonly STATE='/var/lib/knxoh-editor'
readonly CONFIG='/etc/knxoh-editor'
readonly DOCKER='/usr/bin/docker'
readonly UNIT_MARKER='# Managed by knx_to_openhab optional editor installer'
readonly -a units=(knxoh-editor.service knxoh-editor-gateway.service)
export DOCKER_HOST=unix:///run/docker.sock
unset DOCKER_CONTEXT

if [[ "$1" == install ]] && ! /usr/bin/python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 13))'; then
    fail 'Python 3.13 or newer is required as /usr/bin/python3; use DietPi based on Debian 13'
fi

# The optional service uses its own paths. Share the generator's setup/uninstall lock
# without stopping its service or modifying a staged release or updater transaction.
source "$SCRIPT_DIR/../maintenance_lock.sh"
acquire_maintenance_shared_lock || fail 'complete generator setup, or retry after maintenance'

root_dir() {
    local path="$1"
    [[ ! -L "$path" ]] || fail "unsafe directory: $path"
    if [[ -e "$path" ]]; then
        [[ -d "$path" && "$(stat -c '%u:%a' "$path")" == "0:755" ]] || fail "unsafe directory: $path"
    else
        install -d -o root -g root -m 0755 -- "$path"
    fi
}

for path in "$CONFIG" "$STATE" "$CODE"; do root_dir "$path"; done
[[ ! -L "$CONFIG/manage.lock" && ( ! -e "$CONFIG/manage.lock" || -f "$CONFIG/manage.lock" ) ]] || fail 'unsafe installer lock'
exec 8>>"$CONFIG/manage.lock"
flock -n 8 || fail 'another editor installation or removal is in progress'

for unit in "${units[@]}"; do
    unit_file="/etc/systemd/system/$unit"
    fragment=$(systemctl show -p FragmentPath --value "$unit")
    drop_ins=$(systemctl show -p DropInPaths --value "$unit")
    [[ -z "$drop_ins" && ( -z "$fragment" || "$fragment" == "$unit_file" ) ]] || fail "conflicting unit: $unit"
    if [[ -e "$unit_file" || -L "$unit_file" ]]; then
        [[ -f "$unit_file" && ! -L "$unit_file" ]] && \
            grep -Fxq -- "$UNIT_MARKER" "$unit_file" || fail "conflicting unit: $unit"
    elif [[ -n "$fragment" ]]; then
        fail "reload systemd; the registered fragment is missing: $unit"
    fi
done

if [[ "$1" == remove ]]; then
    for unit in "${units[@]}"; do
        if [[ -f "/etc/systemd/system/$unit" ]]; then
            systemctl disable --now "$unit"
            rm -- "/etc/systemd/system/$unit"
        fi
    done
    rm -f -- "$CODE/container.sh" "$CODE/container.py" "$CODE/gateway.py"
    systemctl daemon-reload
    printf 'Editor services removed. Data and gateway configuration were kept in %s and %s.\n' "$STATE" "$CONFIG"
    exit 0
fi

for unit in "${units[@]}"; do
    case "$(systemctl show -p ActiveState --value "$unit")" in
        inactive|failed) ;;
        *) fail "stop $unit before installing or updating" ;;
    esac
done

if [[ "${2:-}" == --with-dependencies ]]; then
    source "$SCRIPT_DIR/dietpi-dependencies.sh"
    prepare_editor_dietpi_dependencies /boot/dietpi/dietpi-software "$DOCKER" /usr/bin/python3
fi
[[ -x "$DOCKER" ]] || fail 'the Docker CLI at /usr/bin/docker is missing'
[[ -S /run/docker.sock ]] || fail 'start a local rootful Docker Engine first'
[[ "$(systemctl show -p LoadState --value docker.service)" == loaded ]] || fail 'docker.service is required'
/usr/bin/python3 -I -c 'import aiohttp' || fail 'install the optional distribution package python3-aiohttp first'
security=$("$DOCKER" info --format '{{json .SecurityOptions}}') || fail 'local Docker Engine is unavailable'
[[ "$security" != *rootless* && "$security" != *userns* ]] || fail 'this PoC requires rootful Docker without user namespace remapping'
if "$DOCKER" container inspect knxoh-editor >/dev/null 2>&1; then
    fail 'the Docker container name knxoh-editor is already in use'
fi

# A pin plus runtime platform and source labels prevent silent tag or architecture drift.
image=$(sed -n "s/^readonly IMAGE='\([^']*\)'$/\1/p" "$SCRIPT_DIR/container.sh")
[[ "$image" =~ ^ghcr\.io/xknx/xknx-editor-web@sha256:[0-9a-f]{64}$ ]] || fail 'invalid image pin'
case "$(uname -m)" in x86_64) arch=amd64 ;; aarch64) arch=arm64 ;; esac
"$DOCKER" pull --platform "linux/$arch" "$image"
metadata=$("$DOCKER" image inspect --format '{{.Os}}/{{.Architecture}} {{index .Config.Labels "org.opencontainers.image.source"}} {{index .Config.Labels "org.opencontainers.image.version"}} {{index .Config.Labels "org.opencontainers.image.revision"}}' "$image")
[[ "$metadata" == "linux/$arch https://github.com/XKNX/xknx-editor 0.17.0 7e03f1949effbbc753317929ccf31710d2b40465" ]] || fail 'unexpected image platform or source metadata'

if [[ ! -f "$STATE/.service-identity" ]]; then
    if getent passwd knxoh-editor >/dev/null || getent group knxoh-editor >/dev/null; then
        fail 'the knxoh-editor user or group already exists without the installer identity marker'
    fi
    useradd --system --user-group --home-dir /nonexistent --shell /usr/sbin/nologin knxoh-editor
    printf '%s:%s\n' "$(id -u knxoh-editor)" "$(id -g knxoh-editor)" > "$STATE/.service-identity"
fi
uid=$(id -u knxoh-editor)
gid=$(id -g knxoh-editor)
[[ "$uid" != 0 && "$gid" != 0 && "$(id -G knxoh-editor)" == "$gid" && \
    ! -L "$STATE/.service-identity" && "$(cat "$STATE/.service-identity")" == "$uid:$gid" ]] || fail 'unexpected editor service identity'

for directory in data projects; do
    target="$STATE/$directory"
    [[ ! -L "$target" ]] || fail "unsafe editor data path: $target"
    if [[ -e "$target" ]]; then
        [[ -d "$target" && "$(stat -c '%u:%g:%a' "$target")" == "$uid:$gid:700" ]] || fail "unsafe editor data path: $target"
    else
        install -d -m 0700 -o knxoh-editor -g knxoh-editor -- "$target"
    fi
done

for item in container.sh container.py gateway.py; do
    [[ ! -L "$CODE/$item" ]] || fail "unsafe installed file: $item"
    install -o root -g root -m 0755 -- "$SCRIPT_DIR/$item" "$CODE/$item"
done
for unit in "${units[@]}"; do
    install -o root -g root -m 0644 -- "$SCRIPT_DIR/$unit" "/etc/systemd/system/$unit"
done
if [[ ! -e "$CONFIG/gateway.env" && ! -L "$CONFIG/gateway.env" ]]; then
    install -o root -g root -m 0600 /dev/null "$CONFIG/gateway.env"
    printf '%s\n' 'KNXOH_EDITOR_ORIGIN=' 'KNXOH_EDITOR_GENERATOR_PORT=8085' 'KNXOH_EDITOR_GATEWAY_PORT=18086' > "$CONFIG/gateway.env"
fi
systemctl daemon-reload
printf 'Editor installed. Configure the HTTPS origin in %s/gateway.env before starting the services.\n' "$CONFIG"
