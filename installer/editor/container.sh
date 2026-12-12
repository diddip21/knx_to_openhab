#!/usr/bin/env bash
set -euo pipefail

# OCI index for XKNX/xknx-editor commit 7e03f1949effbbc753317929ccf31710d2b40465.
readonly IMAGE='ghcr.io/xknx/xknx-editor-web@sha256:1be037975cb37cccfe6024c3cac0aed8da3e2506d869282298740fbec010bd6c'
readonly ID_FILE='/run/knxoh-editor/container.cid'
readonly BRIDGE='/run/knxoh-editor/bridge'
readonly STATE='/var/lib/knxoh-editor'
readonly CODE='/usr/local/libexec/knxoh-editor'
readonly DOCKER='/usr/bin/docker'

case "${1:-}" in
    start)
        install -d -o knxoh-editor -g knxoh-editor -m 0700 -- "$BRIDGE"
        uid=$(id -u knxoh-editor)
        gid=$(id -g knxoh-editor)
        if [[ "$uid" == 0 || "$gid" == 0 ]]; then
            exit 1
        fi
        exec "$DOCKER" run --rm --name knxoh-editor --cidfile "$ID_FILE" --pull never \
            --network none --user "$uid:$gid" --read-only --cap-drop ALL \
            --security-opt no-new-privileges --pids-limit 256 --log-driver none --no-healthcheck \
            --tmpfs /tmp:rw,nosuid,nodev,size=256m --env HOME=/tmp --env XDG_STATE_HOME=/tmp/state \
            --mount "type=bind,src=$CODE/container.py,dst=/container.py,readonly" \
            --mount "type=bind,src=$BRIDGE,dst=/bridge" \
            --mount "type=bind,src=$STATE/data,dst=/data" \
            --mount "type=bind,src=$STATE/projects,dst=/projects" \
            --entrypoint /usr/bin/tini "$IMAGE" -- /app/.venv/bin/python /container.py \
            >/dev/null
        ;;
    stop|cleanup)
        if [[ -f "$ID_FILE" ]]; then
            container=$(<"$ID_FILE")
            [[ "$container" =~ ^[0-9a-f]{64}$ ]] || exit 0
            if [[ "$1" == stop ]]; then
                "$DOCKER" stop --time 20 "$container" >/dev/null 2>&1 || true
            else
                "$DOCKER" rm --force "$container" >/dev/null 2>&1 || true
            fi
        fi
        ;;
    *) exit 2 ;;
esac
