#!/usr/bin/env python3
"""Decode the 7-byte 0xa1 records carried by the tablet's ATT handle 0x15."""

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path


def decode_stream(data):
    """Return records, bytes skipped while resynchronising, and trailing bytes."""
    records = []
    skipped = 0
    pos = data.find(b"\xa1")
    if pos < 0:
        return records, len(data), 0
    skipped += pos
    while pos + 7 <= len(data):
        if data[pos] != 0xA1:
            next_pos = data.find(b"\xa1", pos + 1)
            if next_pos < 0:
                break
            skipped += next_pos - pos
            pos = next_pos
            continue
        item = data[pos : pos + 7]
        records.append(
            {
                "x": int.from_bytes(item[1:3], "little"),
                "y": int.from_bytes(item[3:5], "little"),
                "aux": int.from_bytes(item[5:7], "little"),
                "raw": item.hex(" "),
            }
        )
        pos += 7
    return records, skipped, len(data) - pos


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("--jsonl", type=Path)
    parser.add_argument("--csv", type=Path)
    args = parser.parse_args()

    streams = defaultdict(bytearray)
    timestamps = defaultdict(list)
    with args.input.open() as source:
        for line in source:
            row = json.loads(line)
            if (
                row.get("kind") == "att"
                and row.get("direction") == "rx"
                and row.get("attribute_handle") == 0x15
            ):
                session = row["connection_handle"]
                streams[session].extend(bytes.fromhex(row.get("value_hex", "")))
                timestamps[session].append(row["ts"])

    all_rows = []
    for session in sorted(streams):
        decoded, skipped, trailing = decode_stream(streams[session])
        for index, item in enumerate(decoded):
            all_rows.append(
                {
                    "connection_handle": session,
                    "index": index,
                    "timestamp_first_notification": timestamps[session][0],
                    **item,
                }
            )
        if decoded:
            xs = [item["x"] for item in decoded]
            ys = [item["y"] for item in decoded]
            print(
                f"session={session} records={len(decoded)} "
                f"x={min(xs)}..{max(xs)} y={min(ys)}..{max(ys)} "
                f"skipped={skipped} trailing={trailing} "
                f"aux_top={Counter(item['aux'] for item in decoded).most_common(8)}"
            )

    if args.jsonl:
        with args.jsonl.open("w") as output:
            for row in all_rows:
                output.write(json.dumps(row, ensure_ascii=False) + "\n")
    if args.csv:
        with args.csv.open("w", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=all_rows[0].keys() if all_rows else [])
            if all_rows:
                writer.writeheader()
                writer.writerows(all_rows)

    print(f"total_records={len(all_rows)}")


if __name__ == "__main__":
    main()
