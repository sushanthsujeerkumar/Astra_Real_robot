/* On-screen D-pad + keyboard teleop. Sends {type:'teleop',lin,ang} at 10 Hz
   while a control is held, and a single zero command on release. */
const Teleop = {
  LIN: 0.3, ANG: 1.0,
  lin: 0, ang: 0,
  _timer: null,
  enabled: false,

  init() {
    document.querySelectorAll('.dpad').forEach(pad => this._buildPad(pad));
    window.addEventListener('keydown', e => this._key(e, true));
    window.addEventListener('keyup', e => this._key(e, false));
  },

  _buildPad(pad) {
    const layout = [
      ['blank'], ['up', '▲'], ['blank'],
      ['left', '◀'], ['stop', '■'], ['right', '▶'],
      ['blank'], ['down', '▼'], ['blank'],
    ];
    for (const [dir, label] of layout) {
      const b = document.createElement('button');
      if (dir === 'blank') { b.className = 'blank'; pad.appendChild(b); continue; }
      b.textContent = label;
      b.dataset.dir = dir;
      const press = (e) => { e.preventDefault(); b.classList.add('active'); this._set(dir, true); };
      const release = (e) => { e.preventDefault(); b.classList.remove('active'); this._set(dir, false); };
      b.addEventListener('pointerdown', press);
      b.addEventListener('pointerup', release);
      b.addEventListener('pointerleave', release);
      b.addEventListener('pointercancel', release);
      pad.appendChild(b);
    }
  },

  _key(e, down) {
    if (!this.enabled) return;
    if (e.target.tagName === 'INPUT') return;
    const map = {
      ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right',
      w: 'up', s: 'down', a: 'left', d: 'right',
      W: 'up', S: 'down', A: 'left', D: 'right',
    };
    const dir = map[e.key];
    if (!dir) return;
    e.preventDefault();
    if (down && e.repeat) return;
    this._set(dir, down);
  },

  _set(dir, on) {
    if (!this.enabled && on) return;
    if (dir === 'stop') { this.lin = 0; this.ang = 0; }
    else if (dir === 'up') this.lin = on ? this.LIN : 0;
    else if (dir === 'down') this.lin = on ? -this.LIN : 0;
    else if (dir === 'left') this.ang = on ? this.ANG : 0;
    else if (dir === 'right') this.ang = on ? -this.ANG : 0;

    if (this.lin || this.ang) this._start(); else this._stopSending();
  },

  _start() {
    if (this._timer) return;
    this._timer = setInterval(() => WS.send({ type: 'teleop', lin: this.lin, ang: this.ang }), 100);
  },

  _stopSending() {
    if (this._timer) { clearInterval(this._timer); this._timer = null; }
    WS.send({ type: 'teleop', lin: 0, ang: 0 });
  },
};
