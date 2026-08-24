#!/usr/bin/env python3
"""Local SSE bridge between the XMXHB tablet and the LAN viewer."""

from __future__ import annotations

import json
import os
import queue
import signal
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from miauth.ble.blue import BluePy
from miauth.ble.uuid import UUID
from miauth.mi.miclient import MiClient


ROOT = Path(__file__).resolve().parent.parent
TOKEN = Path(os.environ.get("XMXHB_TOKEN", "~/.config/xmxhb/mi_token")).expanduser()
MAC = os.environ.get("XMXHB_MAC", "")


class ViewerBLE(BluePy):
    def __init__(self, mac, on_notify):
        super().__init__(mac)
        self.on_notify = on_notify
        self.handle_uuids = {}

    def connect(self):
        self.p.connect(self.mac, addrType="random")
        self.p.setDelegate(self)
        chars = self.p.getCharacteristics()
        for ch in chars:
            raw_uuid = str(ch.uuid).lower()
            protocol_uuid = UUID.from_hex(ch.uuid.binVal.hex())
            self.channels[protocol_uuid] = ch
            self.handle_uuids[ch.valHandle] = raw_uuid
        for ch in chars:
            if "NOTIFY" in ch.propertiesToString():
                self.enable_notify(ch)

    def handleNotification(self, handle, data):
        self.on_notify(handle, self.handle_uuids.get(handle), data)
        super().handleNotification(handle, data)


class TabletSession:
    def __init__(self):
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.thread = None
        self.ble = None
        self.client = None
        self.listeners = set()
        self.status = "idle"
        self.detail = "未连接"
        self.last_file_id = None
        self.mode = "live"
        self.points = []
        self.pending_points = []
        self.stroke_buffer = bytearray()
        self.last_ble_packet_mono = None
        self.last_ble_gap_ms = None
        self.saved_event = False
        self.last_error = None

    def snapshot(self):
        with self.lock:
            return {
                "status": self.status,
                "detail": self.detail,
                "last_file_id": self.last_file_id,
                "mode": self.mode,
                "point_count": len(self.points),
                "points": self.points,
                "last_error": self.last_error,
                "ble_gap_ms": self.last_ble_gap_ms,
                "ble_age_ms": (
                    round((time.monotonic() - self.last_ble_packet_mono) * 1000, 1)
                    if self.last_ble_packet_mono is not None
                    else None
                ),
                "server_time_ms": round(time.time() * 1000),
            }

    def status_snapshot(self):
        snapshot = self.snapshot()
        snapshot.pop("points", None)
        return snapshot

    def subscribe(self):
        listener = queue.Queue(maxsize=64)
        with self.lock:
            self.listeners.add(listener)
        return listener

    def unsubscribe(self, listener):
        with self.lock:
            self.listeners.discard(listener)

    def publish(self, event):
        with self.lock:
            listeners = list(self.listeners)
        for listener in listeners:
            try:
                listener.put_nowait(event)
            except queue.Full:
                try:
                    listener.get_nowait()
                    listener.put_nowait(event)
                except queue.Empty:
                    pass

    def set_status(self, status, detail):
        with self.lock:
            self.status = status
            self.detail = detail
        self.publish({"type": "status", **self.snapshot()})

    def start(self, mode="live"):
        with self.lock:
            if self.thread and self.thread.is_alive():
                return False
            self.stop_event.clear()
            self.last_error = None
            self.mode = mode
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()
            return True

    def stop(self):
        self.stop_event.set()
        self.set_status("stopping", "正在断开")

    def _on_notify(self, handle, uuid, data):
        if uuid == UUID.RX:
            if data == b"\x12\x01\x09":
                self.saved_event = True
                self.publish({"type": "saved", "message": "检测到新的保存事件"})
            return

        if uuid != "6e400004-b5a3-f393-e0a9-e50e24dcca9e":
            return

        received = time.monotonic()
        with self.lock:
            if self.last_ble_packet_mono is not None:
                self.last_ble_gap_ms = round((received - self.last_ble_packet_mono) * 1000, 1)
            self.last_ble_packet_mono = received
        self.stroke_buffer.extend(data)
        while len(self.stroke_buffer) >= 7:
            if self.stroke_buffer[0] not in (0xA0, 0xA1):
                candidates = [
                    marker
                    for marker in (
                        self.stroke_buffer.find(b"\xa0", 1),
                        self.stroke_buffer.find(b"\xa1", 1),
                    )
                    if marker >= 0
                ]
                marker = min(candidates) if candidates else -1
                if marker < 0:
                    del self.stroke_buffer[:-6]
                    return
                del self.stroke_buffer[:marker]
                continue
            frame = bytes(self.stroke_buffer[:7])
            del self.stroke_buffer[:7]
            point = {
                "x": int.from_bytes(frame[1:3], "little"),
                "y": int.from_bytes(frame[3:5], "little"),
                "aux": int.from_bytes(frame[5:7], "little"),
                "break": frame[0] == 0xA0,
            }
            with self.lock:
                self.points.append(point)
                self.pending_points.append(point)
                if len(self.points) > 60000:
                    del self.points[: len(self.points) - 60000]

    def _flush_points(self):
        with self.lock:
            if not self.pending_points:
                return
            batch = self.pending_points
            self.pending_points = []
            file_id = self.last_file_id
        self.publish(
            {
                "type": "points",
                "file_id": file_id,
                "points": batch,
                "ble_gap_ms": self.last_ble_gap_ms,
                "server_sent_ms": round(time.time() * 1000),
            }
        )

    def _wait(self, seconds):
        deadline = time.monotonic() + seconds
        while not self.stop_event.is_set() and time.monotonic() < deadline:
            self.ble.p.waitForNotifications(timeout=min(0.1, deadline - time.monotonic()))
            self._flush_points()

    def _request(self, payload, settle=0.8):
        self.client.received_data = b""
        self.ble.write(UUID.TX, payload, resp=True)
        self._wait(settle)
        return self.client.received_data

    def _read_saved_file(self, file_id):
        with self.lock:
            self.last_file_id = file_id.hex()
            self.points = []
            self.pending_points = []
            self.stroke_buffer = bytearray()
        self.publish({"type": "reset", "file_id": self.last_file_id})
        self._request(bytes.fromhex("12 06 03 01") + file_id, settle=3.0)
        self._flush_points()
        # MiHome acknowledges a completed file stream with this frame before
        # continuing to query the device.  Without it the tablet may close the
        # GATT link after a long trajectory transfer.
        self._request(bytes.fromhex("12 05 06") + file_id, settle=0.4)
        self.publish({"type": "file_complete", **self.snapshot()})

    def _sync_files(self):
        self._request(bytes.fromhex("12 01 04"))
        index = self._request(bytes.fromhex("12 01 05"))
        if len(index) >= 7 and index[0] == 0x12 and index[2] == 0x05:
            file_id = index[3:7]
            if file_id.hex() != self.last_file_id:
                self.set_status("syncing", f"读取保存文件 {file_id.hex()}")
                self._read_saved_file(file_id)
                self.set_status("connected", "等待新的保存事件")

    def _start_live_mode(self):
        # These are the exact prelude and switch captured from MiHome's
        # "实时投屏" view. The timestamp is a big-endian Unix time.
        self._request(bytes.fromhex("11 01 01"))
        self._request(bytes.fromhex("11 01 02"))
        self._request(b"\x11\x05\x07" + int(time.time()).to_bytes(4, "big"))
        self._request(bytes.fromhex("12 01 04"))
        with self.lock:
            self.last_file_id = None
            self.points = []
            self.pending_points = []
            self.stroke_buffer = bytearray()
        self.publish({"type": "reset", "file_id": None})
        self._request(bytes.fromhex("12 02 08 01"), settle=0.4)

    def _run(self):
        try:
            if not MAC:
                raise RuntimeError("XMXHB_MAC is not set")
            self.set_status("connecting", "正在连接小黑板")
            self.ble = ViewerBLE(MAC, self._on_notify)
            self.client = MiClient(self.ble, debug=False)
            self.ble.connect()
            self.client.load_token(TOKEN)
            self.client.login()
            if self.mode == "live":
                self.set_status("connecting", "正在开启实时投屏")
                self._start_live_mode()
                self.set_status("connected", "实时投屏中")
            else:
                self.set_status("connected", "已连接，等待保存事件")
                self._sync_files()

            next_poll = time.monotonic() + 6.0
            while not self.stop_event.is_set():
                self.ble.p.waitForNotifications(timeout=0.25)
                self._flush_points()
                if self.mode != "live" and (self.saved_event or time.monotonic() >= next_poll):
                    self.saved_event = False
                    self._sync_files()
                    next_poll = time.monotonic() + 6.0
        except Exception as exc:
            with self.lock:
                self.last_error = repr(exc)
            self.set_status("error", "蓝牙连接或同步失败")
        finally:
            try:
                if self.client:
                    if self.mode == "live" and self.client.get_state() == MiClient.State.COMM:
                        # Captured from MiHome when leaving the "实时投屏" page.
                        # It is followed by a storage query in the app, but the
                        # explicit mode-close frame is sufficient before local
                        # GATT teardown.
                        self.ble.write(UUID.TX, bytes.fromhex("12 02 08 02"), resp=True)
                        self.ble.p.waitForNotifications(timeout=0.2)
                    self.client.disconnect()
            except Exception:
                pass
            with self.lock:
                self.ble = None
                self.client = None
            if self.status != "error":
                self.set_status("idle", "已断开")


SESSION = TabletSession()


class ViewerHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, _format, *_args):
        return

    def send_json(self, payload, status=HTTPStatus.OK):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/status":
            self.send_json(SESSION.status_snapshot())
            return
        if path == "/api/snapshot":
            self.send_json(SESSION.snapshot())
            return
        if path != "/events":
            self.send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        listener = SESSION.subscribe()
        try:
            self.wfile.write(f"data: {json.dumps({'type': 'status', **SESSION.snapshot()})}\n\n".encode())
            self.wfile.flush()
            while True:
                try:
                    event = listener.get(timeout=12)
                    payload = f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode()
                except queue.Empty:
                    payload = b": keepalive\n\n"
                self.wfile.write(payload)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            SESSION.unsubscribe(listener)

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/api/connect":
            started = SESSION.start("live")
            self.send_json({"started": started, **SESSION.snapshot()})
            return
        if path == "/api/disconnect":
            SESSION.stop()
            self.send_json({"stopped": True, **SESSION.snapshot()})
            return
        self.send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)


def main():
    server = ThreadingHTTPServer(("0.0.0.0", 8765), ViewerHandler)

    def stop(_signal, _frame):
        SESSION.stop()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    print("XMXHB viewer bridge listening on 0.0.0.0:8765", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
