#!/usr/bin/env python3
"""Extract 0xa1 trajectory records from xmxhb_live_capture JSONL."""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path


def decode(data: bytes):
    pos = data.find(b"\xa1")
    records = []
    skipped = 0 if pos >= 0 else len(data)
    if pos < 0:
        return records, skipped, 0
    skipped = pos
    while pos + 7 <= len(data):
        if data[pos] != 0xA1:
            next_pos = data.find(b"\xa1", pos + 1)
            if next_pos < 0:
                break
            skipped += next_pos - pos
            pos = next_pos
            continue
        frame = data[pos : pos + 7]
        records.append(
            {
                "x": int.from_bytes(frame[1:3], "little"),
                "y": int.from_bytes(frame[3:5], "little"),
                "aux": int.from_bytes(frame[5:7], "little"),
                "raw": frame.hex(" "),
            }
        )
        pos += 7
    return records, skipped, len(data) - pos


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--jsonl", type=Path, required=True)
    parser.add_argument("--csv", type=Path, required=True)
    args = parser.parse_args()

    streams = defaultdict(bytearray)
    active_id = None
    with args.input.open() as source:
        for line in source:
            item = json.loads(line)
            if item.get("direction") == "notify" and item.get("handle") == 18:
                payload = bytes.fromhex(item["hex"])
                if len(payload) >= 7 and payload[0] == 0x12 and payload[2] == 0x05:
                    active_id = payload[3:7].hex()
            elif item.get("direction") == "notify" and item.get("handle") == 21 and active_id:
                streams[active_id].extend(bytes.fromhex(item["hex"]))

    output = []
    for file_id, data in streams.items():
        records, skipped, trailing = decode(bytes(data))
        if records:
            xs = [record["x"] for record in records]
            ys = [record["y"] for record in records]
            print(
                f"file_id={file_id} records={len(records)} "
                f"x={min(xs)}..{max(xs)} y={min(ys)}..{max(ys)} "
                f"skipped={skipped} trailing={trailing}"
            )
        for index, record in enumerate(records):
            output.append({"file_id": file_id, "index": index, **record})

    with args.jsonl.open("w") as target:
        for item in output:
            target.write(json.dumps(item, ensure_ascii=False) + "\n")
    with args.csv.open("w", newline="") as target:
        if output:
            writer = csv.DictWriter(target, fieldnames=output[0].keys())
            writer.writeheader()
            writer.writerows(output)
    print(f"total_records={len(output)}")


if __name__ == "__main__":
    main()
