#!/usr/bin/env python3
"""Keep an authenticated XMXHB session open and capture saved-file/live data."""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from miauth.ble.uuid import UUID
from miauth.mi.miclient import MiClient

from xmxhb_listener import LoggingBluePy


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mac", nargs="?", default=os.environ.get("XMXHB_MAC", ""))
    parser.add_argument(
        "--token",
        default=os.environ.get("XMXHB_TOKEN", "~/.config/xmxhb/mi_token"),
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--duration", type=float, default=180.0)
    parser.add_argument(
        "--poll-secs",
        type=float,
        default=8.0,
        help="safe storage/index refresh interval; zero disables polling",
    )
    return parser.parse_args()


def now():
    return datetime.now(timezone.utc).isoformat()


def main() -> int:
    args = parse_args()
    if not args.mac:
        print("Set XMXHB_MAC or provide the BLE address as the first argument.", file=sys.stderr)
        return 2
    args.token = str(Path(args.token).expanduser())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    stop = False
    saved_event = False

    def stop_handler(_signum, _frame):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, stop_handler)
    signal.signal(signal.SIGTERM, stop_handler)

    with args.output.open("w", encoding="utf-8") as stream:
        def write(item):
            nonlocal saved_event
            stream.write(json.dumps(item, ensure_ascii=False) + "\n")
            stream.flush()
            if item.get("kind") == "notify" and item.get("hex") == "12 01 09":
                saved_event = True
            print(
                f"{item['ts']} {item.get('kind', 'notify'):8} "
                f"{item.get('state') or '-':8} {item.get('hex', item.get('tx_hex', ''))}",
                flush=True,
            )

        ble = LoggingBluePy(args.mac, write)
        client = MiClient(ble, debug=False)
        ble.client = client

        def request(name, payload, settle=1.0):
            client.received_data = b""
            print(f"TX {name}: {payload.hex(' ')}", flush=True)
            ble.write(UUID.TX, payload, resp=True)
            ble.wait_notify(secs=settle)
            response = client.received_data
            write(
                {
                    "ts": now(),
                    "kind": "request",
                    "name": name,
                    "tx_hex": payload.hex(" "),
                    "rx_hex": response.hex(" "),
                }
            )
            return response

        def read_index():
            request("storage_state", bytes.fromhex("12 01 04"))
            index = request("file_index", bytes.fromhex("12 01 05"))
            # Index replies observed from MiHome start: 12 <len> 05 <file-id:4>.
            if len(index) >= 7 and index[0] == 0x12 and index[2] == 0x05:
                file_id = index[3:7]
                request(
                    "read_file",
                    bytes.fromhex("12 06 03 01") + file_id,
                    settle=3.0,
                )

        try:
            print(f"Connecting to {args.mac}", flush=True)
            client.connect()
            client.load_token(args.token)
            print("Logging in", flush=True)
            client.login()
            print("MiAuth login successful; live capture running", flush=True)
            read_index()

            deadline = time.monotonic() + args.duration
            next_poll = time.monotonic() + args.poll_secs if args.poll_secs > 0 else float("inf")
            while not stop and time.monotonic() < deadline:
                ble.wait_notify(secs=min(1.0, max(0.1, deadline - time.monotonic())))
                if saved_event or time.monotonic() >= next_poll:
                    saved_event = False
                    read_index()
                    next_poll = time.monotonic() + args.poll_secs
        except Exception as exc:
            write({"ts": now(), "kind": "error", "error": repr(exc)})
            print(f"capture failed: {exc!r}", file=sys.stderr, flush=True)
            return 1
        finally:
            try:
                client.disconnect()
            except Exception as exc:
                write({"ts": now(), "kind": "disconnect_warning", "error": repr(exc)})

    print(f"Capture saved to {args.output}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
