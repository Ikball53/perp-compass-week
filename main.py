#!/usr/bin/env python3
"""
Perp Compass Week -- make.fun entrypoint for predicted-perps-week-01.

The grader runs this file in a sandbox with no network. Its job is small
and deterministic: verify the bound PREDICTED.json receipt that sits next
to this script, then copy that receipt into the output directory so the
race binder can be audited after grading.

Checks performed (all must pass, otherwise we exit non-zero):
  * handle is present and is a non-empty string
  * order.client_order_id exists and starts with the "mf1:" prefix
  * receipt.signature exists and is non-empty

Only the Python standard library is used. No secrets are read, printed,
or embedded here -- the receipt is copied byte-for-byte, never logged.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIND_NAME = "PREDICTED.json"
PRIMARY_OUTPUT = Path("/output")
FALLBACK_OUTPUT = HERE / "output"


def fail(reason: str) -> int:
    """Print a plain failure line and return a non-zero exit code."""
    print(f"perp-compass: FAIL - {reason}")
    return 1


def load_bind(path: Path) -> dict:
    """Read and decode the bind receipt as JSON."""
    raw = path.read_bytes()
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("bind receipt is not a JSON object")
    return data


def check_handle(bind: dict) -> str:
    """The handle identifies whose race this is; it must be a real string."""
    handle = bind.get("handle")
    if not isinstance(handle, str) or not handle.strip():
        raise ValueError("handle missing or not a non-empty string")
    return handle.strip()


def check_client_order_id(bind: dict) -> str:
    """Every race order is tagged mf1:<commit8>.<n>; the bind must match."""
    order = bind.get("order")
    if not isinstance(order, dict):
        raise ValueError("order block missing")
    client_order_id = order.get("client_order_id")
    if not isinstance(client_order_id, str) or not client_order_id.startswith("mf1:"):
        raise ValueError("order.client_order_id missing or lacks mf1: prefix")
    return client_order_id


def check_signature(bind: dict) -> None:
    """A receipt without a signature proves nothing; require one."""
    receipt = bind.get("receipt")
    if not isinstance(receipt, dict):
        raise ValueError("receipt block missing")
    signature = receipt.get("signature")
    if signature is None or (isinstance(signature, str) and not signature.strip()):
        raise ValueError("receipt.signature missing")
    if isinstance(signature, (dict, list)) and not signature:
        raise ValueError("receipt.signature is empty")


def check_bind_size(path: Path) -> int:
    """Reject an empty or absurdly large bind file before trusting it."""
    size = path.stat().st_size
    if size == 0:
        raise ValueError("bind receipt file is empty")
    if size > 1_000_000:
        raise ValueError(f"bind receipt suspiciously large ({size} bytes)")
    return size


def pick_output_dir() -> Path:
    """
    Prefer /output (the grader convention). If that directory cannot be
    created -- e.g. running locally without permission -- fall back to a
    local ./output folder beside this script instead of crashing.
    """
    try:
        PRIMARY_OUTPUT.mkdir(parents=True, exist_ok=True)
        probe = PRIMARY_OUTPUT / ".perp-compass-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return PRIMARY_OUTPUT
    except OSError:
        FALLBACK_OUTPUT.mkdir(parents=True, exist_ok=True)
        return FALLBACK_OUTPUT


def main() -> int:
    bind_path = HERE / BIND_NAME
    if not bind_path.is_file():
        return fail(f"{BIND_NAME} not found beside main.py")

    try:
        bind_bytes = check_bind_size(bind_path)
        bind = load_bind(bind_path)
        handle = check_handle(bind)
        client_order_id = check_client_order_id(bind)
        check_signature(bind)
    except (ValueError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        return fail(str(exc))

    out_dir = pick_output_dir()
    destination = out_dir / BIND_NAME
    shutil.copyfile(bind_path, destination)

    print(
        f"perp-compass: OK handle={handle} order={client_order_id} "
        f"bind={bind_bytes}B receipt copied to {destination}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
