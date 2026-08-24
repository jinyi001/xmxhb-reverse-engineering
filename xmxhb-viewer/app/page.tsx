'use client';

import { useEffect, useRef, useState } from 'react';

type Point = { x: number; y: number; aux: number; break?: boolean };
type Rotation = 0 | 90 | 180 | 270;
type ViewerState = {
  status: string;
  detail: string;
  last_file_id: string | null;
  point_count: number;
  points: Point[];
  last_error: string | null;
  ble_gap_ms?: number | null;
  ble_age_ms?: number | null;
  server_time_ms?: number;
};

const initialState: ViewerState = {
  status: 'idle',
  detail: '未连接',
  last_file_id: null,
  point_count: 0,
  points: [],
  last_error: null,
};

function draw(canvas: HTMLCanvasElement, points: Point[], rotation: Rotation) {
  const ratio = window.devicePixelRatio || 1;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  canvas.width = Math.max(1, Math.round(width * ratio));
  canvas.height = Math.max(1, Math.round(height * ratio));
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.scale(ratio, ratio);
  ctx.fillStyle = '#0c1616';
  ctx.fillRect(0, 0, width, height);
  if (!points.length) return;

  const pad = 34;
  const plotWidth = width - pad * 2;
  const plotHeight = height - pad * 2;
  // Live mode uses the board's fixed portrait coordinate system. A perimeter
  // calibration trace measured x=0..20393 and y=63..27200, matching the
  // 20480 x 27307 logical surface. Do not fit each new stroke: that makes old
  // strokes drift whenever a later point expands the bounding box.
  const aspect = rotation === 90 || rotation === 270 ? 27307 / 20480 : 20480 / 27307;
  let contentWidth = Math.min(plotWidth, plotHeight * aspect);
  let contentHeight = contentWidth / aspect;
  if (contentHeight > plotHeight) {
    contentHeight = plotHeight;
    contentWidth = contentHeight * aspect;
  }
  const offsetX = (width - contentWidth) / 2;
  const offsetY = (height - contentHeight) / 2;
  const map = (point: Point) => {
    let x = point.x / 20480;
    let y = point.y / 27307;
    if (rotation === 90) [x, y] = [1 - y, x];
    if (rotation === 180) [x, y] = [1 - x, 1 - y];
    if (rotation === 270) [x, y] = [y, 1 - x];
    return { x: offsetX + x * contentWidth, y: offsetY + y * contentHeight };
  };

  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  ctx.strokeStyle = '#76e7cf';
  ctx.lineWidth = 2.1;
  ctx.shadowColor = '#2ab49a';
  ctx.shadowBlur = 7;
  ctx.beginPath();
  let previous: Point | null = null;
  for (const point of points) {
    const projected = map(point);
    if (point.break) {
      previous = null;
      continue;
    }
    if (!previous || Math.hypot(point.x - previous.x, point.y - previous.y) > 6200) {
      ctx.moveTo(projected.x, projected.y);
    } else {
      ctx.lineTo(projected.x, projected.y);
    }
    previous = point;
  }
  ctx.stroke();
}

export default function Home() {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const pointsRef = useRef<Point[]>([]);
  const pendingPointsRef = useRef<Point[]>([]);
  const frameRef = useRef<number | null>(null);
  const rotationRef = useRef<Rotation>(0);
  const clockOffsetRef = useRef(0);
  const firstPendingAtRef = useRef<number | null>(null);
  const [viewer, setViewer] = useState<ViewerState>(initialState);
  const [points, setPoints] = useState<Point[]>([]);
  const [rotation, setRotation] = useState<Rotation>(0);
  const [latency, setLatency] = useState({ ble: null as number | null, network: null as number | null, render: null as number | null });

  useEffect(() => {
    fetch('/api/snapshot')
      .then((response) => response.json())
      .then((snapshot: ViewerState) => {
        if (snapshot.server_time_ms) clockOffsetRef.current = Date.now() - snapshot.server_time_ms;
        setViewer(snapshot);
        pointsRef.current = snapshot.points || [];
        setPoints(pointsRef.current);
      })
      .catch(() => undefined);

    const stream = new EventSource('/events');
    stream.onmessage = (message) => {
      const event = JSON.parse(message.data);
      if (event.type === 'status' || event.type === 'file_complete') {
        if (event.server_time_ms) clockOffsetRef.current = Date.now() - event.server_time_ms;
        setViewer((current) => ({ ...current, ...event }));
      }
      if (event.type === 'reset') {
        setViewer((current) => ({ ...current, last_file_id: event.file_id, point_count: 0 }));
        pointsRef.current = [];
        pendingPointsRef.current = [];
        setPoints([]);
      }
      if (event.type === 'points') {
        const receivedAt = performance.now();
        if (firstPendingAtRef.current === null) firstPendingAtRef.current = receivedAt;
        pendingPointsRef.current.push(...event.points);
        if (frameRef.current === null) {
          frameRef.current = requestAnimationFrame(() => {
            const incoming = pendingPointsRef.current;
            pendingPointsRef.current = [];
            pointsRef.current = [...pointsRef.current, ...incoming].slice(-60000);
            setPoints(pointsRef.current);
            setViewer((current) => ({ ...current, point_count: pointsRef.current.length }));
            const render = firstPendingAtRef.current === null ? null : performance.now() - firstPendingAtRef.current;
            const network = event.server_sent_ms
              ? Math.max(0, Date.now() - (event.server_sent_ms + clockOffsetRef.current))
              : null;
            setLatency({ ble: event.ble_gap_ms ?? null, network, render });
            firstPendingAtRef.current = null;
            frameRef.current = null;
          });
        }
      }
    };
    return () => {
      stream.close();
      if (frameRef.current !== null) cancelAnimationFrame(frameRef.current);
    };
  }, []);

  useEffect(() => {
    rotationRef.current = rotation;
    const canvas = canvasRef.current;
    if (!canvas) return;
    draw(canvas, points, rotation);
  }, [points, rotation]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const observer = new ResizeObserver(() => draw(canvas, pointsRef.current, rotationRef.current));
    observer.observe(canvas);
    return () => observer.disconnect();
  }, []);

  const connect = async () => {
    await fetch('/api/connect', { method: 'POST' });
  };
  const disconnect = async () => {
    await fetch('/api/disconnect', { method: 'POST' });
  };
  const clearCanvas = () => setPoints([]);

  const active = ['connecting', 'connected', 'syncing'].includes(viewer.status);

  return (
    <main className="viewer-shell">
      <header className="topbar">
        <div>
          <p className="eyebrow">XMXHB05JQD</p>
          <h1>小黑板实时查看</h1>
        </div>
        <div className={`status-pill ${viewer.status}`}>
          <span />
          {active ? viewer.detail : viewer.status === 'error' ? '连接失败' : '未连接'}
        </div>
      </header>

      <section className="workspace">
        <div className="board-wrap">
          <div className="board-toolbar">
            <span>{viewer.last_file_id ? `文件 ${viewer.last_file_id}` : '等待小黑板文件'}</span>
            <span>{viewer.point_count.toLocaleString()} 个笔迹点</span>
          </div>
          <canvas ref={canvasRef} aria-label="小黑板笔迹画布" />
          {!points.length && (
            <div className="empty-state">
              <strong>实时投屏已待命</strong>
              <span>连接后直接书写即可显示，无需按保存。</span>
            </div>
          )}
        </div>

        <aside className="side-panel">
          <section>
            <p className="section-label">连接控制</p>
            <div className="button-stack">
              <button className="primary" onClick={connect} disabled={active}>开启实时投屏</button>
              <button className="secondary" onClick={disconnect} disabled={!active}>关闭投屏并断开</button>
            </div>
          </section>
          <section>
            <p className="section-label">实时模式</p>
            <p className="hint">连接后直接进入实时投屏。每一笔坐标会通过蓝牙连续推送到浏览器，无需按保存；关闭按钮会先退出投屏模式再断开。</p>
          </section>
          <section>
            <p className="section-label">延迟监控</p>
            <div className="latency-grid">
              <span>蓝牙帧间隔 <b>{latency.ble === null ? '—' : `${latency.ble.toFixed(1)} ms`}</b></span>
              <span>LAN / SSE <b>{latency.network === null ? '—' : `${latency.network.toFixed(1)} ms`}</b></span>
              <span>浏览器合帧 <b>{latency.render === null ? '—' : `${latency.render.toFixed(1)} ms`}</b></span>
            </div>
            <p className="hint">前两项反映传输节奏，第三项反映页面渲染排队；笔尖到板端首帧没有硬件时间戳，无法直接精确计时。</p>
          </section>
          <section>
            <p className="section-label">画布</p>
            <label className="orientation-label" htmlFor="rotation">画布旋转</label>
            <select id="rotation" value={rotation} onChange={(event) => setRotation(Number(event.target.value) as Rotation)}>
              <option value="0">0°</option>
              <option value="90">90°</option>
              <option value="180">180°</option>
              <option value="270">270°</option>
            </select>
            <button className="secondary full" onClick={clearCanvas}>仅清空浏览器画布</button>
            <p className="hint">不会清除小黑板文件。</p>
          </section>
          {viewer.last_error && <p className="error-note">{viewer.last_error}</p>}
        </aside>
      </section>
    </main>
  );
}
