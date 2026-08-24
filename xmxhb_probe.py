#!/usr/bin/env python3
"""Send a small set of non-destructive XMXHB application probes after MiAuth."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from miauth.ble.uuid import UUID
from miauth.mi.miclient import MiClient

from xmxhb_listener import LoggingBluePy


PROBES = (
    ("state_01", bytes.fromhex("11 01 01")),
    ("device_state", bytes.fromhex("11 01 02")),
    ("sleep_read", bytes.fromhex("11 01 0d")),
    ("storage_state", bytes.fromhex("12 01 04")),
    ("file_index", bytes.fromhex("12 01 05")),
)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mac", nargs="?", default=os.environ.get("XMXHB_MAC", ""))
    parser.add_argument(
        "--token",
        default=os.environ.get("XMXHB_TOKEN", "~/.config/xmxhb/mi_token"),
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--settle", type=float, default=1.0)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not args.mac:
        print("Set XMXHB_MAC or provide the BLE address as the first argument.", file=sys.stderr)
        return 2
    args.token = str(Path(args.token).expanduser())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    records = []

    def record(item):
        records.append(item)
        print(
            f"{item['ts']} {item.get('state') or '-':8} "
            f"h={item['handle']} {item['hex']}",
            flush=True,
        )

    ble = LoggingBluePy(args.mac, record)
    client = MiClient(ble, debug=False)
    ble.client = client

    try:
        print(f"Connecting to {args.mac}", flush=True)
        client.connect()
        client.load_token(args.token)
        print("Logging in", flush=True)
        client.login()
        print("MiAuth login successful", flush=True)

        for name, command in PROBES:
            client.received_data = b""
            print(f"TX {name}: {command.hex(' ')}", flush=True)
            ble.write(UUID.TX, command, resp=True)
            ble.wait_notify(secs=args.settle)
            response = client.received_data
            print(f"RX {name}: {response.hex(' ') or '<none>'}", flush=True)
            records.append(
                {
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "kind": "probe",
                    "name": name,
                    "tx_hex": command.hex(" "),
                    "rx_hex": response.hex(" "),
                }
            )
            time.sleep(0.2)
    except Exception as exc:
        print(f"probe failed: {exc!r}", file=sys.stderr, flush=True)
        return 1
    finally:
        try:
            client.disconnect()
        except Exception as exc:
            print(f"disconnect warning: {exc!r}", file=sys.stderr, flush=True)

    with args.output.open("w", encoding="utf-8") as stream:
        for item in records:
            stream.write(json.dumps(item, ensure_ascii=False) + "\n")
    print(f"Probe saved to {args.output}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
