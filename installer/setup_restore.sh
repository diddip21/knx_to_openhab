#!/usr/bin/env bash

# Sourced by setup.sh so the failure path can be exercised without host writes.
install_base_python_environment() (
    local venv="$1" requirements="$2" previous=""
    if [[ -L "$venv" || ( -e "$venv" && ! -d "$venv" ) ]]; then
        echo "The base Python environment path is not a regular directory: $venv" >&2
        exit 1
    fi

    if [[ -d "$venv" ]] && ! sudo "$venv/bin/python" -c \
        'import sys; sys.exit(sys.version_info < (3, 13))' >/dev/null 2>&1; then
        previous=$(sudo mktemp -d -- "${venv%/*}/.venv-previous.XXXXXX")
        if ! sudo mv -- "$venv" "$previous/venv"; then
            sudo rmdir -- "$previous"
            exit 1
        fi
        finish_base_venv_migration() {
            local status=$?
            trap - EXIT
            if (( status == 0 )); then
                sudo rm -rf -- "$previous" || \
                    printf 'Could not remove the previous Python environment at %s\n' "$previous" >&2
            elif ! sudo rm -rf -- "$venv" || ! sudo mv -- "$previous/venv" "$venv"; then
                printf 'Could not restore the previous Python environment from %s\n' "$previous" >&2
            else
                sudo rmdir -- "$previous"
            fi
            exit "$status"
        }
        trap finish_base_venv_migration EXIT
    fi

    sudo python3 -m venv "$venv"
    sudo "$venv/bin/python" -c 'import sys; sys.exit(sys.version_info < (3, 13))'
    sudo "$venv/bin/python" -m pip install --upgrade pip
    sudo "$venv/bin/python" -m pip install -r "$requirements"
    sudo "$venv/bin/python" -m pip check
)

restore_previous_services() {
    local exit_status=$?
    trap - EXIT
    release_setup_updater_locks || echo "Could not release setup updater locks." >&2
    if ! release_maintenance_lock; then
        echo "Could not release the setup maintenance lock." >&2
    fi
    if [[ -n "${BIND_PREFLIGHT_CONFIG:-}" ]]; then
        sudo rm -f -- "$BIND_PREFLIGHT_CONFIG" || \
            echo "Could not remove the staged Web UI configuration: $BIND_PREFLIGHT_CONFIG" >&2
        BIND_PREFLIGHT_CONFIG=""
    fi
    if [[ -n "${BIND_PREFLIGHT_CHECKER:-}" ]]; then
        sudo rm -f -- "$BIND_PREFLIGHT_CHECKER" || \
            echo "Could not remove the Web UI port checker: $BIND_PREFLIGHT_CHECKER" >&2
        BIND_PREFLIGHT_CHECKER=""
    fi
    if (( exit_status != 0 && SETUP_COMPLETED == 0 && ${#PREVIOUSLY_ACTIVE_UNITS[@]} > 0 )); then
        echo "Setup failed; restoring services that were active before migration." >&2
        sudo systemctl daemon-reload || true
        for unit in "${PREVIOUSLY_ACTIVE_UNITS[@]}"; do
            if ! sudo systemctl start "$unit"; then
                echo "Could not restore $unit. Check it with: sudo systemctl status $unit" >&2
            fi
        done
    fi
    exit "$exit_status"
}
