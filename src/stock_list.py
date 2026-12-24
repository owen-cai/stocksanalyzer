"""Shared parsing for multiline STOCK_LIST values from .env or the process."""
import os
import re
from pathlib import Path

from dotenv import dotenv_values


_CODE = re.compile(r"(?i)^(?:(?:hk|sh|sz|bj))?(\d{5}|\d{6})$")


def _unquote(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return value.replace("\\n", "\n")


def load_stock_list_text(root):
    """Prefer a nonempty process value, then the parsed multiline .env value."""
    process_value = os.getenv("STOCK_LIST")
    if process_value and process_value.strip():
        return _unquote(process_value)

    path = Path(root) / ".env"
    values = dotenv_values(path) if path.exists() else {}
    if "STOCK_LIST" in values:
        return _unquote(values.get("STOCK_LIST") or "")
    return _unquote(process_value) if process_value is not None else None


def parse_stock_list(text):
    """Return enabled tokens and normalized codes on full-line comments."""
    enabled, excluded = [], set()
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            for token in re.split(r"[,\s]+", stripped.lstrip("#").strip()):
                match = _CODE.fullmatch(token.lstrip("#"))
                if not match:
                    break
                excluded.add(match.group(1))
            continue

        for token in re.split(r"[,\s]+", line.split("#", 1)[0].strip()):
            if token:
                enabled.append(token)

    return list(dict.fromkeys(enabled)), excluded
