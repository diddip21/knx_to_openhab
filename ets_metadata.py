"""Shared, side-effect-free syntax for ETS metadata (see docs/ETS_METADATA.md)."""

import logging
import re

logger = logging.getLogger(__name__)
VALUE_TAGS = {"name", "icon", "semantic", "synonyms"}
FLAG_TAGS = {"debug", "ignore", "influx"}
TRUE_VALUES = {"yes", "true", "t", "1"}
FALSE_VALUES = {"no", "false", "f", "0"}


def description_parts(value):
    """Normalize keys and surrounding whitespace, never user-facing values."""
    if not isinstance(value, str):
        return []
    parts = []
    for token in value.split(";"):
        key, separator, text = token.strip().partition("=")
        key = key.strip().casefold()
        if key:
            parts.append(key + separator + text.strip() if separator else key)
    return parts


def has_tag(value, tag):
    """Only a complete flag token enables a tag; substrings have no effect."""
    return tag in description_parts(value)


def project_flag(comment, key):
    """Read an independent flag; reject invalid values and conflicting repeats."""
    result = None
    for part in description_parts(comment):
        name, separator, text = part.partition("=")
        if name != key:
            continue
        if not separator:
            enabled = True
        elif text.casefold() in TRUE_VALUES | FALSE_VALUES:
            enabled = text.casefold() in TRUE_VALUES
        else:
            raise ValueError(f"Invalid project flag {key}: expected true/false, yes/no, t/f or 1/0")
        if result is not None and enabled != result:
            raise ValueError(f"Conflicting project flag {key}")
        result = enabled
    return result if result is not None else False


def _validate_text(value, context):
    # Legacy fragments and YAML use the same validated source. Escapes in these
    # fragments cannot be losslessly read by the existing metadata converter.
    if not value or any(char in value for char in '"\\\r\n'):
        raise ValueError(f"Invalid {context}: empty value, quote, backslash or newline")
    return value


def description_values(parts):
    """Return supported values. Free prose/unknown tags remain without effect."""
    result = {}
    for part in parts:
        key, separator, value = part.partition("=")
        if key in FLAG_TAGS:
            if separator:
                raise ValueError(f"Invalid tag {key}: use the bare tag without '=...'")
            result[key] = True
        elif key in VALUE_TAGS:
            _validate_text(value, f"tag {key}")
            if key == "icon" and not re.fullmatch(r"[A-Za-z0-9_.:-]+", value):
                raise ValueError("Invalid tag icon: use an icon name")
            if key in {"semantic", "synonyms"}:
                entries = [entry.strip() for entry in value.split(",")]
                if not all(entries):
                    raise ValueError(f"Invalid tag {key}: empty list entry")
                value = ("," if key == "semantic" else ", ").join(entries)
            if key in result:
                logger.warning("Duplicate tag %s: last value wins", key)
            result[key] = value
    return result


def scene_options(parts):
    """Read 1-based scene numbers separately from other tags, producing 0-based options."""
    options = []
    seen = set()
    for part in parts:
        if not re.match(r"^[+\-\d]", part):
            continue
        for entry in part.split(","):
            number, separator, label = entry.strip().partition("=")
            number, label = number.strip(), label.strip()
            if len(label) >= 2 and label.startswith("'") and label.endswith("'"):
                label = label[1:-1]
            if not separator or not re.fullmatch(r"[0-9]+", number):
                raise ValueError("Invalid scene mapping: expected number=label")
            scene = int(number)
            if not 1 <= scene <= 64 or scene in seen:
                raise ValueError("Invalid scene mapping: unique numbers from 1 to 64 required")
            _validate_text(label, "scene label")
            if any(char in label for char in "=;'\r\n"):
                raise ValueError("Invalid scene label: reserved delimiter")
            seen.add(scene)
            options.append(f"{scene - 1}.0={label}")
    return ",".join(options)
