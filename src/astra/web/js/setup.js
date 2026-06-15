/* First-run setup wizard: welcome → PIN → mapping → classrooms → docks → done. */
const Setup = {
  mapViews: {},
  locations: { classrooms: [], docks: [] },

  init() {
    this.mapViews.mapping = new MapView(document.getElementById('map-canvas-mapping'));
    this.mapViews.classrooms = new MapView(document.getElementById('map-canvas-classrooms'));
    this.mapViews.docks = new MapView(document.getElementById('map-canvas-docks'));

    WS.on('map', m => Object.values(this.mapViews).forEach(v => v.setMap(m)));
    WS.on('pose', p => Object.values(this.mapViews).forEach(v => v.setPose(p)));

    document.getElementById('btn-start').onclick = () => {
      App.api('/api/setup/step', { step: 'pin' });
      App.show('pin');
    };

    PinPad.build('pin-pad', 'pin-dots', 'pin-error', (pin) => this._onPinEntered(pin));

    document.getElementById('btn-finish-mapping').onclick = () => this.finishMapping();
    document.getElementById('btn-cancel-wizard').onclick = () => this.cancelWizard();
    document.getElementById('btn-save-classroom').onclick = () =>
      this.saveLocation('classrooms', 'Name this classroom', 'e.g. 102');
    document.getElementById('btn-finish-classrooms').onclick = () => this.toDocks();
    document.getElementById('btn-save-dock').onclick = () =>
      this.saveLocation('docks', 'Name this charging point', 'e.g. Dock 1');
    document.getElementById('btn-finish-setup').onclick = () => this.complete();
    document.getElementById('btn-go-dashboard').onclick = () => location.reload();
  },

  async cancelWizard() {
    const sure = await App.modal('Cancel adding this map? Type YES', 'YES');
    if (sure !== 'YES') return;
    const ok = await App.api('/api/maps/wizard/cancel');
    if (ok) location.reload();
  },

  // ----- PIN (entered twice to confirm) -----
  _pinFirst: null,
  _onPinEntered(pin) {
    if (this._pinFirst === null) {
      this._pinFirst = pin;
      document.getElementById('pin-title').textContent = 'Confirm your PIN';
      document.getElementById('pin-sub').textContent = 'Enter the same PIN once more.';
      PinPad.reset('pin-dots');
      return;
    }
    if (pin !== this._pinFirst) {
      this._pinFirst = null;
      document.getElementById('pin-title').textContent = 'Create an Admin PIN';
      document.getElementById('pin-sub').textContent = 'This protects my settings. 4–6 digits.';
      PinPad.error('pin-dots', 'pin-error', "PINs didn't match — try again");
      return;
    }
    App.api('/api/setup/pin', { pin }).then(ok => {
      if (ok) { App.show('mapping'); Teleop.enabled = true; }
    });
  },

  // ----- mapping -----
  async finishMapping() {
    const btn = document.getElementById('btn-finish-mapping');
    btn.disabled = true; btn.textContent = 'Saving map…';
    const ok = await App.api('/api/setup/finish_mapping');
    btn.disabled = false; btn.textContent = 'Finish Mapping';
    if (ok) {
      App.toast('Map saved! 🗺️');
      App.show('classrooms');
    }
  },

  // ----- classrooms / docks -----
  async saveLocation(kind, title, placeholder) {
    const name = await App.modal(title, placeholder);
    if (!name) return;
    const res = await App.api('/api/setup/save_location', { kind, name });
    if (res) {
      App.toast(`Saved “${name}” ✓`);
      if (!this.locations[kind].some(l => l.name === res.location.name)) {
        this.locations[kind].push(res.location);
      }
      this.renderChips();
    }
  },

  renderChips() {
    for (const [kind, elId, color] of [['classrooms', 'classroom-chips', '#ffb454'],
                                       ['docks', 'dock-chips', '#3ddc84']]) {
      const el = document.getElementById(elId);
      el.innerHTML = '';
      for (const l of this.locations[kind]) {
        const c = document.createElement('span');
        c.className = 'chip'; c.textContent = l.name;
        el.appendChild(c);
      }
      const markers = this.locations[kind].map(l => ({ ...l, color }));
      this.mapViews[kind].setMarkers(markers);
    }
  },

  toDocks() {
    if (this.locations.classrooms.length === 0) {
      App.toast('Save at least one classroom first 🙂');
      return;
    }
    App.api('/api/setup/step', { step: 'docks' });
    App.show('docks');
  },

  async complete() {
    if (this.locations.docks.length === 0) {
      App.toast('Save at least one charging point first 🔋');
      return;
    }
    const btn = document.getElementById('btn-finish-setup');
    btn.disabled = true; btn.textContent = 'Starting navigation…';
    const ok = await App.api('/api/setup/complete');
    btn.disabled = false; btn.textContent = 'Finish Setup ✓';
    if (ok) {
      Teleop.enabled = false;
      App.show('done');
      Confetti.burst('confetti-done');
    }
  },

  // resume a (half-finished) setup wizard after reload
  resume(state) {
    this.locations = state.locations;
    this.renderChips();
    const w = state.wizard || { step: 'welcome', first_run: true };
    const step = w.step;
    // add-map wizard: allow cancelling, tweak the mapping title
    document.getElementById('btn-cancel-wizard').classList.toggle('hidden', !!w.first_run);
    if (!w.first_run) {
      document.getElementById('mapping-title').textContent = 'Show me the new area';
    }
    if (step === 'mapping' || step === 'classrooms' || step === 'docks') Teleop.enabled = true;
    App.show(step, false);
  },
};

/* ----- reusable PIN pad ----- */
const PinPad = {
  pads: {},

  build(padId, dotsId, errId, onComplete) {
    const pad = document.getElementById(padId);
    const state = { value: '', onComplete, dotsId, errId };
    this.pads[dotsId] = state;
    this._renderDots(state);
    const keys = ['1','2','3','4','5','6','7','8','9','⌫','0','✓'];
    pad.innerHTML = '';
    for (const k of keys) {
      const b = document.createElement('button');
      b.className = 'pin-key'; b.textContent = k;
      b.onclick = () => this._press(state, k);
      pad.appendChild(b);
    }
  },

  _press(state, k) {
    document.getElementById(state.errId).textContent = '';
    if (k === '⌫') state.value = state.value.slice(0, -1);
    else if (k === '✓') {
      if (state.value.length >= 4) {
        const v = state.value; state.value = '';
        this._renderDots(state);
        state.onComplete(v);
        return;
      }
    } else if (state.value.length < 6) state.value += k;
    this._renderDots(state);
    if (state.value.length === 6) {
      const v = state.value; state.value = '';
      this._renderDots(state);
      state.onComplete(v);
    }
  },

  _renderDots(state) {
    const dots = document.getElementById(state.dotsId);
    dots.innerHTML = '';
    for (let i = 0; i < 6; i++) {
      const d = document.createElement('div');
      d.className = 'pin-dot' + (i < state.value.length ? ' full' : '');
      dots.appendChild(d);
    }
  },

  reset(dotsId) {
    const s = this.pads[dotsId];
    if (s) { s.value = ''; this._renderDots(s); }
  },

  error(dotsId, errId, msg) {
    this.reset(dotsId);
    const dots = document.getElementById(dotsId);
    document.getElementById(errId).textContent = msg;
    dots.classList.add('shake');
    setTimeout(() => dots.classList.remove('shake'), 450);
  },
};

/* ----- confetti ----- */
const Confetti = {
  burst(canvasId) {
    const c = document.getElementById(canvasId);
    const ctx = c.getContext('2d');
    c.width = c.clientWidth; c.height = c.clientHeight;
    const colors = ['#6c8cff', '#b56cff', '#3ddc84', '#ffb454', '#ff5d73'];
    const parts = Array.from({ length: 160 }, () => ({
      x: c.width / 2 + (Math.random() - 0.5) * 200,
      y: c.height * 0.35,
      vx: (Math.random() - 0.5) * 11,
      vy: -Math.random() * 13 - 3,
      s: Math.random() * 7 + 4,
      r: Math.random() * Math.PI,
      vr: (Math.random() - 0.5) * 0.3,
      col: colors[(Math.random() * colors.length) | 0],
    }));
    let frames = 0;
    const tick = () => {
      ctx.clearRect(0, 0, c.width, c.height);
      for (const p of parts) {
        p.x += p.vx; p.y += p.vy; p.vy += 0.25; p.r += p.vr;
        ctx.save(); ctx.translate(p.x, p.y); ctx.rotate(p.r);
        ctx.fillStyle = p.col; ctx.fillRect(-p.s / 2, -p.s / 2, p.s, p.s * 0.6);
        ctx.restore();
      }
      if (++frames < 220) requestAnimationFrame(tick);
      else ctx.clearRect(0, 0, c.width, c.height);
    };
    tick();
  },
};
