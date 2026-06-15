/* App shell: routing between screens, theming, REST helper, modal, toast. */
const App = {
  state: null,
  current: null,
  // bright "celebration" screens stay light; map/work screens are dark
  LIGHT_SCREENS: ['welcome', 'done', 'arrived'],

  show(name, animate = true) {
    const target = document.getElementById(`screen-${name}`);
    if (!target || this.current === name) return;
    document.body.classList.toggle('light', this.LIGHT_SCREENS.includes(name));
    document.querySelectorAll('.screen').forEach(s => {
      if (s === target) {
        s.classList.remove('hidden', 'exit-left');
      } else if (!s.classList.contains('hidden')) {
        s.classList.add(animate ? 'exit-left' : 'hidden');
        if (animate) setTimeout(() => { s.classList.add('hidden'); s.classList.remove('exit-left'); }, 460);
      }
    });
    this.current = name;
    Attract.poke();
  },

  async api(path, body) {
    try {
      const r = await fetch(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: body ? JSON.stringify(body) : '{}',
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) { this.toast(data.detail || 'Something went wrong'); return null; }
      return data;
    } catch {
      this.toast('Connection error');
      return null;
    }
  },

  // simple promise-based input modal
  modal(title, placeholder) {
    return new Promise(resolve => {
      const back = document.getElementById('modal');
      const input = document.getElementById('modal-input');
      document.getElementById('modal-title').textContent = title;
      input.placeholder = placeholder || '';
      input.value = '';
      back.classList.remove('hidden');
      setTimeout(() => input.focus(), 80);

      const done = (val) => {
        back.classList.add('hidden');
        ok.onclick = cancel.onclick = input.onkeydown = null;
        resolve(val);
      };
      const ok = document.getElementById('modal-ok');
      const cancel = document.getElementById('modal-cancel');
      ok.onclick = () => done(input.value.trim() || null);
      cancel.onclick = () => done(null);
      input.onkeydown = (e) => { if (e.key === 'Enter') done(input.value.trim() || null); };
    });
  },

  toast(msg, ms = 2600) {
    const t = document.getElementById('toast');
    t.textContent = msg;
    t.classList.add('show');
    clearTimeout(this._toastTimer);
    this._toastTimer = setTimeout(() => t.classList.remove('show'), ms);
  },

  applyFontSize(cls) {
    document.body.classList.remove('font-large', 'font-xl');
    if (cls) document.body.classList.add(cls);
    localStorage.setItem('astra-font', cls || '');
  },

  async boot() {
    this.applyFontSize(localStorage.getItem('astra-font') || '');
    Teleop.init();
    Setup.init();
    Trip.init();
    Dashboard.init();
    Settings.init();
    Attract.init();
    WS.connect();

    WS.on('state', s => { this.state = s; });
    WS.on('status', () => {});  // handled by Dashboard

    // fetch initial state with retry (backend may still be starting)
    let state = null;
    for (let i = 0; i < 30 && !state; i++) {
      try { state = await (await fetch('/api/state')).json(); }
      catch { await new Promise(r => setTimeout(r, 1000)); }
    }
    if (!state) { this.toast('Cannot reach Astra backend'); return; }
    this.state = state;

    if (state.wizard && state.wizard.active) {
      Setup.resume(state);
    } else if (state.setup_complete) {
      this.show('dashboard', false);
      Dashboard.greet();
      Dashboard.renderQuickChips();
      if (state.battery) Dashboard.updateBattery(state.battery);
      if (state.status) {
        Dashboard.updateStatus(state.status);
        Trip.onStatus(state.status);
      }
    } else {
      Setup.resume(state);
    }
  },
};

window.addEventListener('DOMContentLoaded', () => App.boot());
