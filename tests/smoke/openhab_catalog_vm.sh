#!/usr/bin/env bash
# Destructive provisioning, ONLY in the dedicated disposable Debian CI VM.
set -Eeuo pipefail
[[ "${CI:-}" == true && "${GITHUB_ACTIONS:-}" == true && "$EUID" == 0 ]]
[[ "$(cat /proc/1/comm)" == systemd ]]
source /etc/os-release
[[ "$ID" == debian && "$VERSION_ID" == 13 ]]
[[ ! -e /opt/knx_to_openhab && ! -e /etc/knx_to_openhab ]]

CATALOG_TIER="${CATALOG_TIER:-short}"
case "$CATALOG_TIER" in short|medium|load) ;; *) exit 2 ;; esac
REPO="$(pwd -P)"
REPORT="$REPO/test-results/openhab-catalog/$CATALOG_TIER"
mkdir -p "$REPORT"
on_exit() {
    result=$?
    systemctl --no-pager --full status openhab knxohui > "$REPORT/services.txt" 2>&1 || true
    journalctl --no-pager -u openhab -u knxohui -n 160 > "$REPORT/journal.txt" 2>&1 || true
    for file in openhab.log events.log; do
        [[ ! -f "/var/log/openhab/$file" ]] || tail -n 300 "/var/log/openhab/$file" > "$REPORT/$file"
    done
    printf '%s\n' "$result" > "$REPORT/exit-status.txt"
}
trap on_exit EXIT

curl --fail --silent --show-error --location --retry 3 \
    https://openhab.jfrog.io/artifactory/api/gpg/key/public |
    gpg --dearmor --yes -o /usr/share/keyrings/openhab.gpg
chmod 0644 /usr/share/keyrings/openhab.gpg
printf '%s\n' \
    'deb [signed-by=/usr/share/keyrings/openhab.gpg] https://openhab.jfrog.io/artifactory/openhab-linuxpkg stable main' \
    > /etc/apt/sources.list.d/openhab.list
apt-get update -qq
apt-cache madison openhab > "$REPORT/package-versions.txt"
OH_VERSION="$(awk '{print $3}' "$REPORT/package-versions.txt" | grep -E '^5\.2\.[0-9]+([.-][0-9A-Za-z.+~-]+)?$' | sort -V | tail -n 1)"
[[ -n "$OH_VERSION" ]]
apt-get install -y --no-install-recommends "openhab=$OH_VERSION" "openhab-addons=$OH_VERSION" \
    > "$REPORT/openhab-install.log" 2>&1
dpkg-query -W -f='${Version}\n' openhab | tee "$REPORT/installed-version.txt" | grep -Fx "$OH_VERSION"
java -version 2> "$REPORT/java-version.txt"
grep -q 'version "21' "$REPORT/java-version.txt"
printf '%s\n' 'remote = false' 'binding = knx,telegram' > /etc/openhab/services/addons.cfg
printf '\n%s\n' 'org.openhab.restauth:allowBasicAuth=true' >> /etc/openhab/services/runtime.cfg

# Install this exact checked-out PR revision through the actual installer.
mkdir -p /opt/knx_to_openhab
rsync -a --exclude .git --exclude .venv --exclude test-results "$REPO/" /opt/knx_to_openhab/
python3 - <<'PY'
import json
from pathlib import Path
path = Path('/opt/knx_to_openhab/web_ui/backend/config.json')
config = json.loads(path.read_text())
config.update(bind_host='127.0.0.1', port=8085, openhab_path='/etc/openhab')
config['auth'] = {'enabled': True, 'mode': 'basic', 'user': 'smoke', 'password': 'smoke-only-not-a-secret-12345'}
config['retention'] = {'days': 14, 'max_backups': 200, 'max_backups_size_mb': 1000}
path.write_text(json.dumps(config))
PY
bash /opt/knx_to_openhab/installer/setup.sh > "$REPORT/installer.log" 2>&1
systemctl is-active --quiet knxohui
systemctl enable --now openhab
systemctl show openhab --property=TimeoutStopUSec > "$REPORT/service-timeouts.txt"

export OPENHAB_SMOKE_USER=ci-openhab-catalog
export OPENHAB_SMOKE_PASSWORD=ci-only-password-not-for-real-systems
ready=0
for _ in $(seq 1 150); do
    if curl --fail --silent --max-time 3 http://127.0.0.1:8080/rest/items >/dev/null; then
        ready=1
        break
    fi
    sleep 4
done
[[ "$ready" == 1 ]]
python3 tests/smoke/create_openhab_admin.py "$OPENHAB_SMOKE_USER" "$OPENHAB_SMOKE_PASSWORD" \
    > "$REPORT/admin-signup.log" 2>&1
# Matching openhab-addons is installed locally. Use Karaf's supported feature
# installation and record resolver failures instead of relying on a silent
# asynchronous add-on queue or external Maven availability.
export OPENHAB_HOME=/usr/share/openhab OPENHAB_CONF=/etc/openhab OPENHAB_USERDATA=/var/lib/openhab
export KARAF_HOME=/usr/share/openhab/runtime KARAF_BASE=/var/lib/openhab KARAF_DATA=/var/lib/openhab
export KARAF_ETC=/var/lib/openhab/etc
timeout 180 /usr/share/openhab/runtime/bin/client -u openhab -p habopen -r 20 -b \
    > "$REPORT/addon-install-console.log" 2>&1 <<'KARAF'
feature:install openhab-binding-knx openhab-binding-telegram
feature:list -i
KARAF
# Installing features can refresh REST bundles. Re-establish authenticated
# readiness after that refresh before starting any deployment/log baseline.
python3 tests/smoke/create_openhab_admin.py "$OPENHAB_SMOKE_USER" "$OPENHAB_SMOKE_PASSWORD" \
    > "$REPORT/admin-after-bindings.log" 2>&1
# REST becoming reachable precedes add-on and auth-registry initialization.
# Establish a stable authenticated binding-ready condition before log baselines.
PYTHONPATH="$REPO" /opt/knx_to_openhab/venv/bin/python - "$REPORT" <<'PY'
import json
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from tests.smoke.verify_openhab_rest import fetch
deadline = time.monotonic() + 240
stable = None
diagnostic = {}
previous_activity = None
while time.monotonic() < deadline:
    try:
        # FeatureInstaller can still be waiting for a .kar repository and then
        # refresh the already-visible bindings. Such a late refresh interrupts
        # the first KNX connection. Require an idle initializer as well as REST
        # readiness, rather than treating installed=true as final startup.
        activity = [
            line for line in Path('/var/log/openhab/openhab.log').read_text().splitlines()
            if 'FeatureInstaller' in line or 'Starting openHAB' in line
        ][-20:]
        if activity != previous_activity:
            stable = None
            previous_activity = activity
        diagnostic['startup_activity'] = activity
        diagnostic['addon_configuration'] = fetch('/services/org.openhab.addons/config')
        types = fetch('/thing-types/knx:ip')
        addons = {name: fetch('/addons/binding-' + name) for name in ('knx', 'telegram')}
        diagnostic.update(thing_type=types, addons=addons)
        assert types['UID'] == 'knx:ip'
        assert all(addon['installed'] is True for addon in addons.values())
        fetch('/links')
        if stable is None:
            stable = time.monotonic()
        diagnostic['stable_seconds'] = time.monotonic() - stable
        if diagnostic['stable_seconds'] >= 30:
            break
    except (HTTPError, URLError, AssertionError, KeyError) as error:
        diagnostic['last_error'] = repr(error)
        stable = None
    Path(sys.argv[1], 'readiness.json').write_text(json.dumps(diagnostic, indent=2))
    time.sleep(1)
else:
    raise SystemExit('Authenticated REST and required bindings never became ready')
PY
# Baselines are required for BOTH log files; no missing-log success path.
test -f /var/log/openhab/openhab.log
test -f /var/log/openhab/events.log
PYTHONPATH="$REPO" /opt/knx_to_openhab/venv/bin/python -m tests.smoke.web_deploy_e2e \
    --tier "$CATALOG_TIER" --reports "$REPORT" 2>&1 | tee "$REPORT/web-deploy.log"
systemctl is-active --quiet knxohui openhab
