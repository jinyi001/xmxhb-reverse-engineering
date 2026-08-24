#!/usr/bin/env python3
"""Read-only notification capture for Xiaomi XMXHB05JQD.

The script authenticates with the existing MiAuth token, subscribes to the
device's notification characteristics, and writes raw notification fragments
to JSONL.  It deliberately sends no application-layer commands after login.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from bluepy import btle
from miauth.ble.blue import BluePy
from miauth.ble.uuid import UUID
from miauth.mi.miclient import MiClient


class LoggingBluePy(BluePy):
    """BluePy transport that records notification origin before MiAuth sees it."""

    def __init__(self, mac: str, write_record):
        super().__init__(mac)
        self.write_record = write_record
        self.handle_info: dict[int, dict[str, str | None]] = {}
        self.client = None

    def connect(self):
        # This mirrors miauth's BluePy.connect(), but records the value handle
        # before enabling notifications so early authentication frames are not
        # attributed to an unknown source.
        self.p.connect(self.mac, btle.ADDR_TYPE_RANDOM)
        self.p.setDelegate(self)

        chars = self.p.getCharacteristics()
        for ch in chars:
            raw_uuid = str(ch.uuid).lower()
            protocol_uuid = UUID.from_hex(ch.uuid.binVal.hex())
            self.channels[protocol_uuid] = ch
            self.handle_info[ch.valHandle] = {
                "uuid": raw_uuid,
                "protocol_uuid": protocol_uuid,
                "properties": ch.propertiesToString(),
            }

        for ch in chars:
            if "NOTIFY" in ch.propertiesToString():
                self.enable_notify(ch)

    def handleNotification(self, handle, data):
        info = self.handle_info.get(handle, {})
        state = None
        if self.client is not None:
            try:
                state = self.client.get_state().name
            except (IndexError, AttributeError):
                state = None

        self.write_record(
            {
                "ts": datetime.now(timezone.utc).isoformat(),
                "direction": "notify",
                "state": state,
                "handle": handle,
                "uuid": info.get("uuid"),
                "protocol_uuid": info.get("protocol_uuid"),
                "properties": info.get("properties"),
                "length": len(data),
                "hex": data.hex(" "),
            }
        )
        super().handleNotification(handle, data)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mac",
        nargs="?",
        default=os.environ.get("XMXHB_MAC", ""),
        help="BLE address; may also be supplied as XMXHB_MAC",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("XMXHB_TOKEN", "~/.config/xmxhb/mi_token"),
        help="MiAuth token file",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="JSONL output path (default: xmxhb-capture-<UTC>.jsonl)",
    )
    parser.add_argument("--duration", type=float, default=300.0)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not args.mac:
        print("Set XMXHB_MAC or provide the BLE address as the first argument.", file=sys.stderr)
        return 2
    args.token = str(Path(args.token).expanduser())
    output = args.output or Path(
        "xmxhb-capture-"
        + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        + ".jsonl"
    )
    output.parent.mkdir(parents=True, exist_ok=True)

    stop = False

    def request_stop(_signum, _frame):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    with output.open("w", encoding="utf-8") as stream:
        def write_record(record):
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            stream.flush()
            print(
                f"{record['ts']} {record['state'] or '-':8} "
                f"{record['protocol_uuid'] or record['uuid'] or '?'} "
                f"h={record['handle']} n={record['length']} {record['hex']}",
                flush=True,
            )

        ble = LoggingBluePy(args.mac, write_record)
        client = MiClient(ble, debug=False)
        ble.client = client

        try:
            print(f"Connecting to {args.mac}", flush=True)
            client.connect()
            print("Loading MiAuth token", flush=True)
            client.load_token(args.token)
            print("Logging in", flush=True)
            client.login()
            print("MiAuth login successful; passive capture is running", flush=True)
            client.received_data = b""

            deadline = time.monotonic() + args.duration
            while not stop and time.monotonic() < deadline:
                ble.wait_notify(secs=min(1.0, max(0.1, deadline - time.monotonic())))
                # MiClient uses this buffer for command replies.  No command
                # is issued in passive mode, so bound its memory usage.
                client.received_data = b""
        except (btle.BTLEException, OSError, ValueError) as exc:
            print(f"capture failed: {exc}", file=sys.stderr, flush=True)
            return 1
        finally:
            try:
                client.disconnect()
            except Exception:
                pass

    print(f"Capture saved to {output}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
