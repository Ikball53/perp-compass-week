#!/usr/bin/env python3
"""Perp Compass Week - entrypoint.

Reads the bound prediction receipt sitting next to this file, checks the
three fields the grader cares about, then mirrors the receipt into the
output folder so it can be collected after the run.
"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RECEIPT_NAME = "PREDICTED.json"
TAG_PREFIX = "mf1:"


def load_receipt(path):
    """Parse the receipt JSON, raising a readable error on failure."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise SystemExit(f"cannot read {path}: {exc}") from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SystemExit(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise SystemExit(f"{path} must contain a JSON object")
    return data


def check_receipt(data):
    """Return a list of problems; empty means the receipt is usable."""
    problems = []

    handle = data.get("handle")
    if not isinstance(handle, str) or not handle.strip():
        problems.append("handle is missing or empty")

    order = data.get("order")
    client_order_id = order.get("client_order_id") if isinstance(order, dict) else None
    if not isinstance(client_order_id, str) or not client_order_id.startswith(TAG_PREFIX):
        problems.append(f"order.client_order_id must start with {TAG_PREFIX!r}")

    receipt = data.get("receipt")
    signature = receipt.get("signature") if isinstance(receipt, dict) else None
    if not isinstance(signature, str) or not signature.strip():
        problems.append("receipt.signature is missing or empty")

    return problems


def pick_output_dir():
    """Prefer the grader mount /output, fall back to ./output locally."""
    preferred = Path("/output")
    try:
        preferred.mkdir(parents=True, exist_ok=True)
        probe = preferred / ".write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return preferred
    except OSError:
        fallback = HERE / "output"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def mirror_receipt(source_path, destination_dir):
    """Copy receipt bytes verbatim into the output directory."""
    destination = destination_dir / RECEIPT_NAME
    destination.write_bytes(source_path.read_bytes())
    return destination


def summarise(data, destination):
    """Human-readable confirmation printed after a successful copy."""
    order = data.get("order") or {}
    receipt = data.get("receipt") or {}
    lines = [
        "Perp Compass Week receipt validated and mirrored",
        f"  handle: {data.get('handle')}",
        f"  client_order_id: {order.get('client_order_id')}",
        f"  signature: {str(receipt.get('signature'))[:16]}...",
        f"  copied to: {destination}",
    ]
    return "\n".join(lines)


def main(argv=None):
    source = HERE / RECEIPT_NAME
    if not source.is_file():
        cwd_candidate = Path.cwd() / RECEIPT_NAME
        if cwd_candidate.is_file():
            source = cwd_candidate
        else:
            print(f"missing {RECEIPT_NAME} next to main.py", file=sys.stderr)
            return 1

    data = load_receipt(source)
    problems = check_receipt(data)
    if problems:
        for problem in problems:
            print(f"invalid receipt: {problem}", file=sys.stderr)
        return 1

    destination = mirror_receipt(source, pick_output_dir())
    print(summarise(data, destination))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
