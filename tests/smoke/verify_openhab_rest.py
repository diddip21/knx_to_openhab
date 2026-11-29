"""Compare real openHAB REST objects against committed semantic expectations."""

from __future__ import annotations

import base64
import json
import os
from urllib.request import Request, urlopen

BASE_URL = "http://127.0.0.1:8080/rest"


def fetch(endpoint):
    headers = {"Accept": "application/json"}
    user = os.environ["OPENHAB_SMOKE_USER"]
    password = os.environ["OPENHAB_SMOKE_PASSWORD"]
    token = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
    headers["Authorization"] = f"Basic {token}"
    with urlopen(Request(BASE_URL + endpoint, headers=headers), timeout=15) as response:
        return json.load(response)


def compare(expected, items, things, links, owned_items=(), owned_channels=()):
    """Pure comparison; wrong link targets, stale objects and metadata fail too."""
    errors = []
    if not all(isinstance(value, list) for value in (items, things, links)):
        return ["REST collections must be lists"]
    model = expected["model"]
    actual_items = {item["name"]: item for item in items}
    actual_things = {thing["UID"]: thing for thing in things}
    wanted_links = {
        (name, item["channel"]) for name, item in model["items"].items() if item.get("channel")
    }
    actual_links = {(link["itemName"], link["channelUID"]) for link in links}
    wanted_channels = {
        f"{uid}:{name}"
        for uid, thing in model["things"].items()
        for name in thing.get("channels", {})
    }
    live_channels = {channel["uid"] for thing in things for channel in thing.get("channels", [])}
    for name in sorted(set(owned_items) - set(model["items"])):
        if name in actual_items:
            errors.append(f"Stale Item {name}")
    for uid in sorted(set(owned_channels) - wanted_channels):
        if uid in live_channels:
            errors.append(f"Stale Channel {uid}")
    for name, wanted in model["items"].items():
        item = actual_items.get(name)
        if item is None:
            errors.append(f"Missing Item {name}")
            continue
        item_type = wanted["type"] + (":" + wanted["dimension"] if wanted.get("dimension") else "")
        for key, value in (
            ("type", item_type),
            ("label", wanted.get("label", "")),
            ("category", wanted.get("icon", "")),
        ):
            if (item.get(key) or "") != value:
                errors.append(f"Item {name}.{key}: {item.get(key)!r} != {value!r}")
        for key, source in (("groupNames", "groups"), ("tags", "tags")):
            if set(item.get(key, [])) != set(wanted.get(source, [])):
                errors.append(f"Item {name}.{key} differs")
        # Do not allow a prior fixture's HomeKit/Alexa namespace to survive.
        metadata = item.get("metadata", {})
        for namespace in set(wanted.get("metadata", {})) | {"homekit", "alexa", "synonyms"}:
            desired = wanted.get("metadata", {}).get(namespace)
            observed = metadata.get(namespace)
            if desired is None:
                if observed is not None:
                    errors.append(f"Unexpected metadata {name}.{namespace}")
                continue
            if observed is None or observed.get("value") != desired.get("value"):
                errors.append(f"Metadata {name}.{namespace} value differs: {observed!r}")
            elif observed.get("config", {}) != desired.get("config", {}):
                errors.append(f"Metadata {name}.{namespace} config differs: {observed!r}")
            for key, value in desired.get("config", {}).items():
                actual_value = ((observed or {}).get("config") or {}).get(key)
                if isinstance(value, bool) and type(actual_value) is not bool:
                    errors.append(
                        f"Metadata {name}.{namespace}.{key} is not boolean: {actual_value!r}"
                    )
            if namespace == "homekit" and "instance" in desired.get("config", {}):
                instance = (observed or {}).get("config", {}).get("instance")
                # bool subclasses int in Python: True == 1 must never turn an
                # invalid bridge selection into an accepted numeric instance.
                if type(instance) not in (int, float):
                    errors.append(f"Metadata {name}.homekit instance is not numeric: {instance!r}")
    for uid, wanted in model["things"].items():
        thing = actual_things.get(uid)
        if thing is None:
            errors.append(f"Missing Thing {uid}")
            continue
        status = thing.get("statusInfo", {})
        state = status.get("status", "MISSING")
        status_key = (
            state if state == "ONLINE" else state + ":" + status.get("statusDetail", "NONE")
        )
        if status_key not in expected["allowed_status"][uid]:
            errors.append(f"Unexpected Thing status {uid}: {status}")
        if wanted.get("bridge") != thing.get("bridgeUID"):
            errors.append(f"Thing {uid} bridge differs")
        for key, value in wanted.get("config", {}).items():
            if thing.get("configuration", {}).get(key) != value:
                errors.append(f"Thing {uid} configuration {key} differs")
        channels = {channel["uid"]: channel for channel in thing.get("channels", [])}
        if set(channels) != {f"{uid}:{name}" for name in wanted.get("channels", {})}:
            errors.append(f"Thing {uid} channel inventory differs")
        for name, channel in wanted.get("channels", {}).items():
            actual = channels.get(f"{uid}:{name}", {})
            if actual.get("channelTypeUID") != "knx:" + channel["type"]:
                errors.append(f"Channel {uid}:{name} type differs")
            for key, value in channel.get("config", {}).items():
                if actual.get("configuration", {}).get(key) != value:
                    errors.append(f"Channel {uid}:{name} configuration {key} differs")
    relevant_links = {
        pair
        for pair in actual_links
        if pair[0] in set(owned_items) | set(model["items"])
        or pair[1] in set(owned_channels) | wanted_channels
    }
    if relevant_links != wanted_links:
        errors.append(
            f"Links differ: missing={sorted(wanted_links - relevant_links)}, extra={sorted(relevant_links - wanted_links)}"
        )
    return errors


def verify(expected, owned_items=(), owned_channels=()):
    namespaces = {"homekit", "alexa", "synonyms"}
    for item in expected["model"]["items"].values():
        namespaces.update(item.get("metadata", {}))
    items = fetch("/items?recursive=false&metadata=" + ",".join(sorted(namespaces)))
    things = fetch("/things")
    links = fetch("/links")
    errors = compare(expected, items, things, links, owned_items, owned_channels)
    return errors, {"items": items, "things": things, "links": links}
