"""Token-free HomeKit setup through the installer's restricted local file helper."""

from __future__ import annotations

import argparse
import json
import subprocess

from homekit_config import bridge_count

COMMAND = ["/usr/bin/sudo", "-n", "/usr/local/sbin/knxohui-service-update", "homekit-bridges"]
ERROR_CODES = {
    "setup_required",
    "invalid_count",
    "invalid_request",
    "conflict",
    "busy",
    "not_verified",
}


class HomekitBridgeError(ValueError):
    def __init__(self, message: str, code="unavailable", status=502):
        super().__init__(message)
        self.code = code
        self.status = status


class HomekitBridgeClient:
    def _request(self, count=None):
        payload = {"action": "status"} if count is None else {"action": "ensure", "count": count}
        try:
            process = subprocess.run(
                COMMAND,
                input=json.dumps(payload),
                text=True,
                capture_output=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            raise HomekitBridgeError(
                "Local HomeKit helper unavailable; run the installer/permission repair.",
                "setup_required",
                503,
            ) from None
        try:
            result = json.loads(process.stdout)
            if not isinstance(result, dict):
                raise ValueError
            if process.returncode:
                code = result.get("code")
                code = code if code in ERROR_CODES else "setup_required"
                status = (
                    400
                    if code.startswith("invalid_")
                    else (503 if code == "setup_required" else 409)
                )
                raise HomekitBridgeError(
                    "Local HomeKit file configuration requires attention.", code, status
                )
            for key in ("configured_count", "first_port", "last_port"):
                if type(result.get(key)) is not int or not 1 <= result[key] <= 65535:
                    raise ValueError
            if result["last_port"] != result["first_port"] + result["configured_count"] - 1:
                raise ValueError
            if count is not None and result["configured_count"] < count:
                raise HomekitBridgeError(
                    "Local HomeKit file configuration was not verified.", "not_verified", 409
                )
            response = {key: result[key] for key in ("configured_count", "first_port", "last_port")}
            response.update(
                changed=result.get("changed") is True,
                backup_created=result.get("backup_created") is True,
                runtime_status="not_checked",
                configuration_source="files",
            )
            return response
        except HomekitBridgeError:
            raise
        except (ValueError, UnicodeError):
            raise HomekitBridgeError(
                "Invalid local HomeKit helper response.", "setup_required", 503
            ) from None

    def status(self):
        return self._request()

    def ensure_count(self, requested):
        count = bridge_count({"homekit_bridge_count": requested})
        if count > 65535:
            raise HomekitBridgeError("Invalid bridge count.", "invalid_count", 400)
        return self._request(count)


def configured_client():
    return HomekitBridgeClient()


def main():
    parser = argparse.ArgumentParser(description="Inspect or add HomeKit bridges using local files")
    parser.add_argument(
        "--count", type=int, help="Persist at least this many bridges; never remove bridges"
    )
    args = parser.parse_args()
    try:
        client = configured_client()
        result = client.status() if args.count is None else client.ensure_count(args.count)
    except (HomekitBridgeError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
