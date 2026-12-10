# KNX → OpenHAB Web UI

Lightweight Flask web interface for `knxproject_to_openhab.py`. Upload KNX project files, preview the building structure, generate OpenHAB configuration, review diffs, and deploy — all from a browser.

## Quick Start

```bash
# On Raspberry Pi / DietPi, from a dev checkout
git clone --branch dev https://github.com/diddip21/knx_to_openhab.git
cd knx_to_openhab
sudo apt-get update
sudo apt-get install -y rsync
sudo bash installer/setup.sh

# Default access on the Pi: http://127.0.0.1:8085
# Remote access: use an SSH tunnel or explicitly configure a LAN bind / HTTPS proxy.
```

## Architecture

```
web_ui/
├── backend/
│   ├── app.py              # Flask routes, auth, SSE
│   ├── jobs.py             # Job queue, staging, deploy, backup
│   ├── storage.py          # JSON persistence, atomic writes
│   ├── updater.py          # Git-based self-update via GitHub API
│   ├── service_manager.py  # systemd service control
│   ├── config.json         # Local development defaults only
│   └── gunicorn_conf.py    # Production gunicorn config
├── templates/
│   └── index.html          # Single-page application
├── static/
│   ├── app.js              # Frontend logic, SSE, diff viewer
│   └── style.css           # CSS with custom properties
└── api_schema.json         # API documentation
```

## Local Development

For a consistent setup and start command, use the repository scripts documented
in the [Developer Guide](../docs/DEVELOPER_GUIDE.md#quick-start). The development
server listens on `http://localhost:5000` on Linux/macOS and Windows.

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/upload` | Upload `.knxproj` file, create job |
| GET | `/api/jobs` | List all jobs |
| GET | `/api/job/<id>` | Get job details |
| GET | `/api/job/<id>/events` | SSE live log stream |
| GET | `/api/job/<id>/diff` | Diff stats for job files |
| POST | `/api/job/<id>/rerun` | Re-run job with same input |
| POST | `/api/job/<id>/deploy` | Deploy staged files to live OpenHAB |
| POST | `/api/job/<id>/rollback` | Restore from backup |
| DELETE | `/api/job/<id>` | Delete job |
| GET | `/api/job/<id>/preview` | Building structure preview |
| GET | `/api/file/preview` | Read file content (live/staged/backup) |
| GET | `/api/config` | Read main config.json |
| POST | `/api/config` | Write main config.json |
| GET | `/api/config/schema` | Return config JSON Schema |
| POST | `/api/project/preview` | Parse knxproj, return building tree |
| POST | `/api/service/restart` | Restart a systemd service |
| GET | `/api/service/<name>/status` | Check service status |
| GET | `/api/version` | Current git version info |
| GET | `/api/version/check` | Check GitHub for updates |
| POST | `/api/version/update` | Trigger self-update |
| GET | `/api/service/<service>/status` | Runtime and autostart status |
| POST | `/api/service/<service>/actions/<action>` | Start, stop, enable or disable `openhab.service` or `evcc.service` |
| GET | `/api/service/<service>/journal` | Recent systemd journal for one service |
| GET | `/api/service/<openhab|evcc>/version` | Installed package and APT candidate |
| POST | `/api/service/updates/<refresh|openhab|evcc>` | Refresh package lists or update one package |
| GET | `/api/status` | Health check (no auth) |

Full schema: see `api_schema.json`.

### Manage openHAB and evcc services

The **Dienste** panel shows the current runtime and autostart status for both
systemd units. **Starten** and **Stoppen** control the running service. The
**Autostart** action controls whether systemd starts the unit at boot. Use
**Dienstlogs** to read the latest 100 journal lines for that unit and **Logs neu laden**
to fetch a fresh snapshot. Journal entries for stopped services remain available
according to the host's journal retention.

These controls require a sign-in with a personal Web UI password. After upgrading an
existing installation, run `sudo bash installer/migrate_sudoers.sh` from the updated
installation directory to grant the new service permissions. Setup and permission repair
install the same restricted policy.

### openHAB and evcc package updates

The Services panel compares the installed Debian package with the candidate from the local APT
package lists. Use **Paketlisten prüfen** to refresh those lists, then update either package
individually. The update follows the configured APT repository (including an evcc nightly
repository, if configured). Review the upstream release notes before a major upgrade. Manual,
Docker, and other non-APT installations are shown as unsupported; they are never modified.

The update installs the exact APT version shown in the confirmation. If the candidate changes
before installation, it aborts and asks you to check again. The update runs in the background.
The UI reports completion or failure; existing generated
openHAB configuration is not replaced by the Web UI. A personal Web UI password is required.
After upgrading an existing Web UI installation from a version before this feature, run
`cd /opt/knx_to_openhab && sudo bash installer/setup.sh` once over SSH. No interactive
terminal is required: setup preserves an existing user-chosen password, or generates a
random password and displays it once when no usable password exists. Save that output before
continuing. Setup validates the credential configuration before stopping services or
changing packages and runtime data. If setup fails after stopping services, it attempts to
restart the services that were active before migration. A Web UI update that cannot restart
the new version restores the previous application commit and dependencies, then attempts to
restart the previous service. This step is also performed by `install.sh` on a new
installation. The APT candidate can be newer than the version displayed before refreshing
the package lists; the selected package is the only one explicitly upgraded.

Example screens with illustrative versions:

![Both packages have updates](../docs/screenshots/issue-41-updates-available.png)

![evcc is not an APT package](../docs/screenshots/issue-41-no-apt-package.png)

On an installed system, runtime settings live in `/etc/knx_to_openhab/config.json`,
generator rules live in `/var/lib/knx_to_openhab/generator.json`, and the Argon2id UI
password hash is stored in `/etc/knx_to_openhab/secrets.env`. When setup has no existing
password to preserve, it generates a unique password and displays it once. Existing
user-chosen passwords are preserved during migration, while the shipped default is replaced.
Jobs and uploads
live in `/var/lib/knx_to_openhab/jobs`, staging output in
`/var/lib/knx_to_openhab/staging`, and backup archives in
`/var/backups/knx_to_openhab`. The installer migrates existing files before
switching the application to these paths. The tracked `backend/config.json` is
only used for local development and must not be edited to configure production.

## Configuration

Production runtime config in `/etc/knx_to_openhab/config.json`:

```json
{
  "openhab_path": "openhab",
  "jobs_dir": "/var/lib/knx_to_openhab/jobs",
  "staging_dir": "/var/lib/knx_to_openhab/staging",
  "generated_dir": "/var/lib/knx_to_openhab/generated",
  "backups_dir": "/var/backups/knx_to_openhab",
  "bind_host": "127.0.0.1",
  "port": 8085,
  "trusted_proxy_hops": 0,
  "session_max_age_seconds": 43200,
  "auth": {
    "enabled": true,
    "mode": "basic",
    "user": "admin"
  },
  "retention": {
    "days": 14,
    "max_backups": 50,
    "max_backups_size_mb": 500
  }
}
```

The default binds only to the local machine. Setup asks before retaining a legacy
LAN-wide bind. To allow direct LAN access, deliberately set `bind_host` to the
device's private interface address and restart the service. For HTTPS, keep the
application on loopback behind a reverse proxy and set `trusted_proxy_hops` to
the exact number of trusted proxies (usually `1`). The proxy must set
`X-Forwarded-Proto`; session cookies are marked `Secure` when the request is
recognized as HTTPS. HTTP Basic is the default; set `auth.mode` to `session` to
keep the sign-in page and revocable sessions. Basic-mode writes accept the
application's same origin and explicitly allowed HTTPS origins. Session-mode
writes use the session cookie and `X-CSRF-Token`. Use HTTPS for network access.

## Troubleshooting

```bash
# Check if server is running
curl http://localhost:8085/api/status

# View logs
sudo journalctl -u knxohui.service -f

# Restart service
sudo systemctl restart knxohui.service

# Check port
netstat -tulpn | grep 8085
```

Deploy writes only the configured generator outputs (`items`, `things`,
`sitemaps`, `persistence`, `rules`, and optional YAML) plus the three generated
reports. Targets must be existing regular files inside the effective OpenHAB
configuration root. Symlinks and traversal paths are rejected. Rollback
restores those managed files from the selected full-tree backup and leaves
manually maintained files untouched.
