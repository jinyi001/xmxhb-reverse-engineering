# XMXHB05JQD Linux reverse engineering

Research notes and experimental tools for the Xiaomi Mijia LCD Writing Tablet Storage Edition (`XMXHB05JQD`).

The repository contains:

- BLE/MiAuth notification capture and safe application probes;
- decoders for the tablet's 7-byte trajectory records;
- a small LAN viewer for the experimentally confirmed live-projection mode;
- a sanitized protocol note in [`docs/reverse-engineering.md`](docs/reverse-engineering.md).

Raw Android BTSnoop logs, handwriting captures, authentication logs, the Xiaomi APK, device addresses, tokens, and local machine paths are intentionally excluded.

## Safety

The tools require a user-supplied device address and MiAuth token. Set them through environment variables or command-line options; never commit either value.

```sh
export XMXHB_MAC='AA:BB:CC:DD:EE:FF'
export XMXHB_TOKEN="$HOME/.config/xmxhb/mi_token"
```

The `11 01 0a` application command clears files on the tablet and is intentionally not implemented by the safe probe. Do not write unknown values to BLE or USB vendor endpoints.

## Python tools

The scripts use the public `miauth` implementation and BluePy. Install those dependencies according to the versions supported by your Linux distribution, then run a read-only probe:

```sh
python3 xmxhb_probe.py --output /tmp/xmxhb-probe.jsonl
```

The live capture tool can poll the file index and request saved files, while the passive listener sends no application-layer command after login.

## Viewer

The viewer has two parts:

1. `xmxhb-viewer/xmxhb_viewer_server.py` authenticates to the tablet and exposes a local HTTP/SSE bridge on port `8765`.
2. `xmxhb-viewer/` contains the browser UI.

Run the bridge first, then start the frontend with the package manager of your choice. The frontend proxies `/api` and `/events` to the bridge.

This is experimental research software. It has only been tested with the target device and should not be treated as a general XP-Pen/UGEE driver.

