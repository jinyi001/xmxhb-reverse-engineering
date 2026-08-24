# XMXHB05JQD protocol notes

## Scope

These notes describe observations from a Xiaomi Mijia LCD Writing Tablet Storage Edition, model `XMXHB05JQD`. Device-specific addresses, authentication material, Android capture files, handwriting samples, and host-specific paths are omitted.

## BLE layout

The device advertises a Xiaomi FE95 service and a Nordic UART Service (NUS):

- FE95: `0000fe95-0000-1000-8000-00805f9b34fb`
- NUS: `6e400001-b5a3-f393-e0a9-e50e24dcca9e`
- NUS TX/write: `6e400002-b5a3-f393-e0a9-e50e24dcca9e`
- NUS RX/notify: `6e400003-b5a3-f393-e0a9-e50e24dcca9e`
- NUS vendor notify: `6e400004-b5a3-f393-e0a9-e50e24dcca9e`

The data channel is not an unauthenticated UART. A MiAuth registration/login exchange is required, followed by the device's encrypted session setup. Token, bind-key, and session-key material must remain outside the repository.

## Application commands observed after authentication

The following application-layer commands have been observed and/or replayed in a controlled session:

| Command | Meaning | Safety |
| --- | --- | --- |
| `11 01 01` | State request | Read-only |
| `11 01 02` | Device-state request | Read-only |
| `11 01 0d` | Read automatic-sleep setting | Read-only |
| `11 05 0e <u32>` | Set automatic-sleep setting | Changes configuration |
| `12 01 04` | Storage/file-state request | Read-only |
| `12 01 05` | File-index request | Read-only |
| `12 06 03 01 <file-id:4>` | Request a saved file | Read-only transfer |
| `12 05 06 <file-id:4>` | Acknowledge a completed file stream | Read-only transfer |
| `12 02 08 01` | Enable live projection | Changes mode |
| `12 02 08 02` | Disable live projection | Restores mode |
| `11 01 0a` | Clear tablet files | **Destructive; intentionally not used by the safe tools** |

The sleep value is a little-endian 32-bit number of seconds. The observed “never” value is `0f ff ff ff`.

## Trajectory records

File and live-projection notifications carry a stream of 7-byte records. The observed record forms are:

```text
a1 <x:u16-le> <y:u16-le> <aux:u16-le>  # point
a0 <x:u16-le> <y:u16-le> 00 00          # stroke break/lift marker
```

For saved files, the phone first selects a file ID and the board then sends the stream through the vendor-notify path. In live projection mode, the phone enables `12 02 08 01` and receives points without pressing the save button.

The meaning of every `aux` value has not been completely mapped; it appears to contain pressure/status/trajectory information rather than a simple boolean pen state.

## USB observations

USB enumeration reports:

- VID:PID `28bd:6016`;
- manufacturer string `HANVON UGEE`;
- product string `M_BPU14AA_UA`;
- three HID interfaces;
- no mass-storage, CDC-ACM, or DFU interface.

The HID report descriptors advertise a digitizer-style interface with report ID `7`, X/Y fields, pressure-like data, and tilt-like fields. However, passive tests did not receive any input reports while using the board, so USB is not considered a working handwriting transport. The third interface exposes a vendor-specific 20-byte OUT endpoint; no unknown data has been written to it.

The numeric `/dev/hidrawN` assignment is not stable across reconnects. Identify an interface through sysfs rather than assuming a fixed hidraw number.

## Authentication/session behavior

Older firmware sessions can require the tablet to sleep and wake before a token-only login succeeds. A failed login may report that the previous session was not reset. Avoid repeated registration attempts and never publish authentication logs.

## References

- [Xiaomi MiAuth](https://github.com/dnandha/miauth)
- [DIGImend kernel tablet drivers](https://github.com/DIGImend/digimend-kernel-drivers)
- [OpenTabletDriver supported tablets](https://opentabletdriver.net/Tablets)
- [Related XP-Pen USB packet example](https://github.com/kdaic/xp-pen_driver)

