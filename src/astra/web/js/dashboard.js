/* Dashboard: chat with Astra, battery ring, status banner. */
const Dashboard = {
  typingMsg: null,
  greeted: false,

  init() {
    document.getElementById('btn-send').onclick = () => this.send();
    document.getElementById('chat-input').addEventListener('keydown', e => {
      if (e.key === 'Enter') this.send();
    });
    document.getElementById('btn-cancel-nav').onclick = () => App.api('/api/nav/cancel');
    document.getElementById('btn-settings').onclick = () => Settings.open();
    document.getElementById('btn-whereami').onclick = () => WhereAmI.open();
    document.getElementById('btn-close-whereami').onclick = () => WhereAmI.close();

    WS.on('chat_token', m => this.appendToken(m.text));
    WS.on('chat_done', () => this.finishTyping());
    WS.on('announce', m => this.addMsg('robot', m.text));
    WS.on('battery', m => this.updateBattery(m));
    WS.on('status', m => this.updateStatus(m));
  },

  greet() {
    if (this.greeted) return;
    this.greeted = true;
    this.addMsg('robot',
      "Hi! I'm Astra, your university guide robot. 👋\n" +
      "Ask me anything, or tell me which classroom you need — I'll walk you there!");
    this.renderQuickChips();
  },

  clearChat() {
    document.getElementById('chat-log').innerHTML = '';
    this.typingMsg = null;
    this.greeted = false;
    fetch('/api/chat/clear', { method: 'POST' }).catch(() => {});
  },

  renderQuickChips() {
    const el = document.getElementById('quick-chips');
    el.innerHTML = '';
    const rooms = (App.state?.locations?.classrooms || []).slice(0, 5);
    for (const r of rooms) {
      const c = document.createElement('span');
      c.className = 'chip';
      c.textContent = `Take me to ${r.name}`;
      c.onclick = () => { document.getElementById('chat-input').value = c.textContent; this.send(); };
      el.appendChild(c);
    }
  },

  send() {
    const input = document.getElementById('chat-input');
    const text = input.value.trim();
    if (!text || this.typingMsg) return;
    input.value = '';
    this.addMsg('user', text);
    this.typingMsg = this.addMsg('robot', '');
    this.typingMsg.classList.add('typing');
    WS.send({ type: 'chat', text });
  },

  addMsg(who, text) {
    const log = document.getElementById('chat-log');
    const div = document.createElement('div');
    div.className = `msg ${who}`;
    div.textContent = text;
    log.appendChild(div);
    log.scrollTop = log.scrollHeight;
    return div;
  },

  appendToken(tok) {
    if (!this.typingMsg) {
      this.typingMsg = this.addMsg('robot', '');
      this.typingMsg.classList.add('typing');
    }
    this.typingMsg.textContent += tok;
    const log = document.getElementById('chat-log');
    log.scrollTop = log.scrollHeight;
  },

  finishTyping() {
    if (this.typingMsg) {
      this.typingMsg.classList.remove('typing');
      if (!this.typingMsg.textContent) this.typingMsg.remove();
      this.typingMsg = null;
    }
  },

  updateBattery(m) {
    if (m.pct == null) return;
    const arc = document.getElementById('battery-arc');
    const txt = document.getElementById('battery-text');
    arc.style.strokeDashoffset = 100 - m.pct;
    arc.style.stroke = m.pct < 20 ? 'var(--bad)' : (m.pct < 50 ? 'var(--warn)' : 'var(--good)');
    txt.textContent = `${Math.round(m.pct)}${m.charging ? '⚡' : '%'}`;
  },

  updateStatus(m) {
    const pill = document.getElementById('status-pill');
    const banner = document.getElementById('nav-banner');
    const bannerText = document.getElementById('nav-banner-text');
    pill.className = 'status-pill';

    if (m.estopped) {
      pill.textContent = '✋ Emergency stopped';
      pill.classList.add('stopped');
      banner.classList.add('hidden');
    } else if (m.state === 'navigating') {
      pill.textContent = `Guiding to ${m.target}`;
      pill.classList.add('active');
      banner.classList.add('hidden');   // full-screen trip view handles this
    } else if (m.state === 'returning_to_dock') {
      pill.textContent = '🔋 Returning to charger';
      pill.classList.add('active');
      banner.classList.remove('hidden');
      bannerText.textContent = `🔋 Battery low — heading to ${m.target} to charge`;
    } else if (m.state === 'charging') {
      pill.textContent = '⚡ Charging';
      pill.classList.add('charging');
      banner.classList.add('hidden');
    } else if (m.state === 'relocalizing') {
      pill.textContent = '📍 Finding my position…';
      pill.classList.add('active');
      banner.classList.add('hidden');
    } else if (m.nav_ready === false && App.state?.setup_complete) {
      pill.textContent = '🔄 Preparing navigation…';
      banner.classList.add('hidden');
    } else {
      pill.textContent = 'Idle';
      banner.classList.add('hidden');
    }
  },
};

/* ----- idle attract screen: invites students over, fresh chat per student ----- */
const Attract = {
  IDLE_MS: 120000,
  _timer: null,

  init() {
    ['pointerdown', 'keydown', 'touchstart'].forEach(ev =>
      window.addEventListener(ev, () => this.poke(), { passive: true }));
    document.getElementById('screen-attract').addEventListener('pointerdown', (e) => {
      e.stopPropagation();
      App.show('dashboard');
      Dashboard.greet();
    });
    this.poke();
  },

  poke() {
    clearTimeout(this._timer);
    this._timer = setTimeout(() => this.engage(), this.IDLE_MS);
  },

  engage() {
    const status = App.state?.status || {};
    const busy = ['navigating', 'returning_to_dock', 'estopped'].includes(status.state);
    if (App.current !== 'dashboard' || busy || document.body.classList.contains('modal-open')) {
      this.poke();   // not the right moment — try again later
      return;
    }
    Dashboard.clearChat();   // privacy: next student starts fresh
    App.show('attract');
  },
};

/* ----- "Where am I?" live map overlay (also used for admin tap-to-set-pose) ----- */
const WhereAmI = {
  mapView: null,
  onPick: null,

  open(pickMode = false, onPick = null) {
    this.onPick = pickMode ? onPick : null;
    document.querySelector('#whereami-overlay h2').textContent =
      pickMode ? '👆 Tap the robot’s REAL location' : '📍 You are here';
    document.getElementById('whereami-overlay').classList.remove('hidden');
    if (!this.mapView) {
      const canvas = document.getElementById('map-canvas-whereami');
      this.mapView = new MapView(canvas);
      WS.on('map', m => this.mapView.setMap(m));
      WS.on('pose', p => this.mapView.setPose(p));
      canvas.addEventListener('pointerdown', (e) => {
        if (!this.onPick) return;
        const r = canvas.getBoundingClientRect();
        const w = this.mapView.canvasToWorld(e.clientX - r.left, e.clientY - r.top);
        if (w) { const cb = this.onPick; this.onPick = null; cb(w); }
      });
    }
    const locs = App.state?.locations || { classrooms: [], docks: [] };
    this.mapView.setMarkers([
      ...locs.classrooms.map(l => ({ ...l, color: '#ff9f0a' })),
      ...locs.docks.map(l => ({ ...l, color: '#30d158' })),
    ]);
    WS.send({ type: 'request_map' });
  },

  close() {
    this.onPick = null;
    document.getElementById('whereami-overlay').classList.add('hidden');
  },
};

/* ----- arrival chime (WebAudio, no asset files) ----- */
const Chime = {
  _ctx: null,

  ctx() {
    if (!this._ctx) this._ctx = new (window.AudioContext || window.webkitAudioContext)();
    if (this._ctx.state === 'suspended') this._ctx.resume().catch(() => {});
    return this._ctx;
  },

  play() {
    try {
      const ctx = this.ctx();
      const t = ctx.currentTime;
      [[523.25, 0], [659.25, 0.12], [783.99, 0.24]].forEach(([freq, dt]) => {
        const o = ctx.createOscillator();
        const g = ctx.createGain();
        o.type = 'sine'; o.frequency.value = freq;
        g.gain.setValueAtTime(0, t + dt);
        g.gain.linearRampToValueAtTime(0.25, t + dt + 0.03);
        g.gain.exponentialRampToValueAtTime(0.001, t + dt + 0.9);
        o.connect(g); g.connect(ctx.destination);
        o.start(t + dt); o.stop(t + dt + 1.0);
      });
    } catch { /* audio unavailable — fine */ }
  },
};
