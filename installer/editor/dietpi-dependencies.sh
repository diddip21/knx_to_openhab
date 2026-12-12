#!/usr/bin/env bash

prepare_editor_dietpi_dependencies() {
    local catalog="$1" docker_cli="$2" python="$3" docker_unit_state
    [[ -x "$catalog" ]] || fail '--with-dependencies requires DietPi-Software'

    docker_unit_state=$(systemctl show -p LoadState --value docker.service) || \
        fail 'could not inspect the existing Docker service'
    if [[ ! -x "$docker_cli" && "$docker_unit_state" == not-found ]]; then
        "$catalog" install 162 || fail 'DietPi-Software could not install Docker (162)'
        systemctl start docker.service || fail 'could not start the Docker service installed by DietPi'
    fi
    # Keep package provisioning separate from the editor service and generator venv.
    if ! "$python" -I -c 'import aiohttp' >/dev/null 2>&1; then
        if ! apt-get update -qq || ! apt-get install -y --no-install-recommends -- python3-aiohttp; then
            fail 'APT could not install the optional package python3-aiohttp'
        fi
    fi
}
