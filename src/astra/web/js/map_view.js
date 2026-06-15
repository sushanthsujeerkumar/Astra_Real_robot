/* Renders the occupancy grid + robot pose + route + saved location pins on a canvas. */
class MapView {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.map = null;        // {w,h,resolution,origin,img}
    this.pose = null;       // {x,y,yaw}
    this.markers = [];      // [{name,x,y,color}]
    this.path = [];         // [[x,y],...] planned route (world coords)
    this.dest = null;       // {x,y,name} destination pin
    this._raf = null;
    new ResizeObserver(() => this.draw()).observe(canvas);
  }

  setMap(msg) {
    const { w, h } = msg;
    const raw = Uint8Array.from(atob(msg.data_b64), c => c.charCodeAt(0));
    const img = new ImageData(w, h);
    for (let i = 0; i < raw.length; i++) {
      const v = raw[i];
      let r, g, b, a = 255;
      if (v === 255) { r = g = b = 0; a = 0; }             // unknown -> transparent
      else if (v >= 65) { r = 235; g = 238; b = 248; }      // occupied -> bright walls
      else { r = 42; g = 46; b = 58; }                      // free -> dark floor
      const o = i * 4;
      img.data[o] = r; img.data[o + 1] = g; img.data[o + 2] = b; img.data[o + 3] = a;
    }
    this.map = { w, h, resolution: msg.resolution, origin: msg.origin, img };
    this.off = document.createElement('canvas');
    this.off.width = w; this.off.height = h;
    this.off.getContext('2d').putImageData(img, 0, 0);
    this.draw();
  }

  setPose(p) { this.pose = p; this.draw(); }
  setMarkers(list) { this.markers = list; this.draw(); }
  setPath(points) { this.path = points || []; this.draw(); }
  setDestination(dest) { this.dest = dest; this.draw(); }

  worldToCanvas(wx, wy, t) {
    const px = (wx - this.map.origin.x) / this.map.resolution;
    const py = (wy - this.map.origin.y) / this.map.resolution;
    return [t.ox + px * t.s, t.oy + (this.map.h - py) * t.s];
  }

  canvasToWorld(cx, cy) {
    if (!this.map || !this._t) return null;
    const t = this._t;
    const px = (cx - t.ox) / t.s;
    const py = this.map.h - (cy - t.oy) / t.s;
    return {
      x: px * this.map.resolution + this.map.origin.x,
      y: py * this.map.resolution + this.map.origin.y,
    };
  }

  draw() {
    if (this._raf) return;
    this._raf = requestAnimationFrame(() => { this._raf = null; this._draw(); });
  }

  _draw() {
    const c = this.canvas, ctx = this.ctx;
    const W = c.clientWidth, H = c.clientHeight;
    if (!W || !H) return;
    if (c.width !== W || c.height !== H) { c.width = W; c.height = H; }
    ctx.clearRect(0, 0, W, H);
    if (!this.map) {
      ctx.fillStyle = 'rgba(200,205,220,.7)';
      ctx.font = '600 15px sans-serif'; ctx.textAlign = 'center';
      ctx.fillText('Waiting for map… drive me around to start mapping!', W / 2, H / 2);
      return;
    }
    const { w, h } = this.map;
    const s = Math.min(W / w, H / h) * 0.95;
    const t = { s, ox: (W - w * s) / 2, oy: (H - h * s) / 2 };
    this._t = t;

    // soft card behind the map
    ctx.save();
    ctx.fillStyle = 'rgba(255,255,255,.05)';
    ctx.shadowColor = 'rgba(0,0,0,.35)'; ctx.shadowBlur = 24;
    ctx.beginPath();
    ctx.roundRect(t.ox - 8, t.oy - 8, w * s + 16, h * s + 16, 18);
    ctx.fill();
    ctx.restore();

    ctx.save();
    ctx.imageSmoothingEnabled = false;
    ctx.translate(t.ox, t.oy);
    ctx.scale(t.s, -t.s);              // flip Y: grid row 0 is bottom of world
    ctx.translate(0, -h);
    ctx.drawImage(this.off, 0, 0);
    ctx.restore();

    // planned route (Uber-style line)
    if (this.path.length > 1) {
      ctx.save();
      ctx.lineJoin = 'round'; ctx.lineCap = 'round';
      ctx.beginPath();
      const [x0, y0] = this.worldToCanvas(this.path[0][0], this.path[0][1], t);
      ctx.moveTo(x0, y0);
      for (let i = 1; i < this.path.length; i++) {
        const [x, y] = this.worldToCanvas(this.path[i][0], this.path[i][1], t);
        ctx.lineTo(x, y);
      }
      ctx.strokeStyle = 'rgba(10,132,255,.3)'; ctx.lineWidth = 9; ctx.stroke();
      ctx.strokeStyle = '#0a84ff'; ctx.lineWidth = 4.5; ctx.stroke();
      ctx.restore();
    }

    // markers
    for (const m of this.markers) {
      const [x, y] = this.worldToCanvas(m.x, m.y, t);
      ctx.fillStyle = m.color || '#ff9f0a';
      ctx.beginPath(); ctx.arc(x, y, 7, 0, Math.PI * 2); ctx.fill();
      ctx.strokeStyle = 'rgba(255,255,255,.9)'; ctx.lineWidth = 2; ctx.stroke();
      ctx.fillStyle = '#f2f2f7';
      ctx.font = '700 12px sans-serif'; ctx.textAlign = 'center';
      ctx.fillText(m.name, x, y - 12);
    }

    // destination pin
    if (this.dest) {
      const [x, y] = this.worldToCanvas(this.dest.x, this.dest.y, t);
      ctx.save();
      ctx.translate(x, y);
      // pin body
      ctx.fillStyle = '#0a84ff';
      ctx.beginPath();
      ctx.arc(0, -16, 11, Math.PI * 0.85, Math.PI * 0.15);
      ctx.lineTo(0, 2);
      ctx.closePath();
      ctx.shadowColor = 'rgba(10,132,255,.55)'; ctx.shadowBlur = 12;
      ctx.fill();
      ctx.shadowBlur = 0;
      ctx.fillStyle = '#fff';
      ctx.beginPath(); ctx.arc(0, -16, 4.5, 0, Math.PI * 2); ctx.fill();
      if (this.dest.name) {
        ctx.fillStyle = '#f2f2f7';
        ctx.font = '800 13px sans-serif'; ctx.textAlign = 'center';
        ctx.fillText(this.dest.name, 0, -34);
      }
      ctx.restore();
    }

    // robot
    if (this.pose) {
      const [x, y] = this.worldToCanvas(this.pose.x, this.pose.y, t);
      const a = -this.pose.yaw;        // canvas Y is flipped
      ctx.save();
      ctx.translate(x, y);
      // halo
      ctx.fillStyle = 'rgba(10,132,255,.2)';
      ctx.beginPath(); ctx.arc(0, 0, 16, 0, Math.PI * 2); ctx.fill();
      ctx.rotate(a);
      ctx.shadowColor = 'rgba(10,132,255,.6)'; ctx.shadowBlur = 10;
      ctx.fillStyle = '#30b5ff';
      ctx.beginPath();
      ctx.moveTo(11, 0); ctx.lineTo(-8, 7); ctx.lineTo(-4, 0); ctx.lineTo(-8, -7);
      ctx.closePath(); ctx.fill();
      ctx.restore();
    }
  }
}
