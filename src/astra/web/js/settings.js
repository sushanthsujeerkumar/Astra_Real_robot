/* Admin settings: PIN gate, location management, battery override, reset. */
const Settings = {
  token: null,

  init() {
    PinPad.build('settings-pin-pad', 'settings-pin-dots', 'settings-pin-error',
                 (pin) => this.verify(pin));
    document.getElementById('btn-close-settings').onclick = () => this.close();
    const slider = document.getElementById('battery-slider');
    slider.oninput = () => {
      document.getElementById('battery-slider-val').textContent = `${slider.value}%`;
    };
    document.getElementById('btn-apply-battery').onclick = () =>
      this.api('/api/battery', 'POST', { percentage: Number(slider.value) })
        .then(ok => ok && App.toast(`Battery set to ${slider.value}%`));
    document.getElementById('btn-change-pin').onclick = () => this.changePin();
    document.getElementById('btn-reset').onclick = () => this.factoryReset();
    document.getElementById('btn-add-map').onclick = () => this.addMap();
    document.getElementById('btn-relocalize').onclick = async () => {
      if (await this.api('/api/relocalize', 'POST')) {
        App.toast('Re-localizing — I\'ll spin in place for ~20 s 📍');
        this.close();
      }
    };
    document.getElementById('btn-set-pose').onclick = () => {
      WhereAmI.open(true, async (w) => {
        if (await this.api('/api/set_pose', 'POST', { x: w.x, y: w.y })) {
          App.toast('Position set — spinning to confirm heading 📍');
          WhereAmI.close();
          this.close();
        }
      });
    };

    const row = document.getElementById('font-size-row');
    const saved = localStorage.getItem('astra-font') || '';
    row.querySelectorAll('button').forEach(b => {
      b.classList.toggle('sel', b.dataset.size === saved);
      b.onclick = () => {
        App.applyFontSize(b.dataset.size);
        row.querySelectorAll('button').forEach(x => x.classList.toggle('sel', x === b));
      };
    });
  },

  open() {
    this.token = null;
    document.getElementById('settings-gate').classList.remove('hidden');
    document.getElementById('settings-panels').classList.add('hidden');
    PinPad.reset('settings-pin-dots');
    App.show('settings');
  },

  close() {
    App.show('dashboard');
  },

  async verify(pin) {
    try {
      const r = await fetch('/api/pin/verify', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pin }),
      });
      if (!r.ok) throw new Error();
      this.token = (await r.json()).token;
      document.getElementById('settings-gate').classList.add('hidden');
      document.getElementById('settings-panels').classList.remove('hidden');
      this.renderLocations();
    } catch {
      PinPad.error('settings-pin-dots', 'settings-pin-error', 'Wrong PIN');
    }
  },

  async api(path, method, body) {
    try {
      const r = await fetch(path, {
        method,
        headers: { 'Content-Type': 'application/json', 'X-Astra-Token': this.token },
        body: body ? JSON.stringify(body) : undefined,
      });
      if (!r.ok) { App.toast((await r.json()).detail || 'Error'); return null; }
      return await r.json();
    } catch { App.toast('Connection error'); return null; }
  },

  async renderLocations() {
    const state = await (await fetch('/api/state')).json();
    App.state = state;
    this.renderMaps(state);
    const activeMap = (state.maps || []).find(m => m.active);
    document.getElementById('loc-map-name').textContent =
      activeMap ? `on “${activeMap.name}”` : '';
    for (const [kind, elId] of [['classrooms', 'settings-classrooms'],
                                ['docks', 'settings-docks']]) {
      const ul = document.getElementById(elId);
      ul.innerHTML = '';
      const items = state.locations[kind];
      if (!items.length) {
        ul.innerHTML = '<li class="muted">None saved</li>';
        continue;
      }
      for (const loc of items) {
        const li = document.createElement('li');
        const span = document.createElement('span');
        span.textContent = `${loc.name}  (${loc.x.toFixed(1)}, ${loc.y.toFixed(1)})`;
        const actions = document.createElement('div');
        actions.className = 'loc-actions';
        const rename = document.createElement('button');
        rename.textContent = 'Rename';
        rename.onclick = async () => {
          const name = await App.modal(`Rename “${loc.name}”`, loc.name);
          if (name && await this.api(`/api/locations/${kind}/${encodeURIComponent(loc.name)}`, 'PUT', { name })) {
            this.renderLocations();
          }
        };
        const del = document.createElement('button');
        del.textContent = 'Delete';
        del.onclick = async () => {
          if (await this.api(`/api/locations/${kind}/${encodeURIComponent(loc.name)}`, 'DELETE')) {
            App.toast(`Deleted “${loc.name}”`);
            this.renderLocations();
          }
        };
        actions.append(rename, del);
        li.append(span, actions);
        ul.appendChild(li);
      }
    }
    Dashboard.renderQuickChips();
  },

  renderMaps(state) {
    const ul = document.getElementById('settings-maps');
    ul.innerHTML = '';
    for (const m of state.maps || []) {
      const li = document.createElement('li');
      const span = document.createElement('span');
      span.textContent = `${m.name} — ${m.classrooms} classrooms, ${m.docks} docks`;
      if (m.active) {
        const b = document.createElement('span');
        b.className = 'badge'; b.textContent = 'ACTIVE';
        span.appendChild(b);
      }
      const actions = document.createElement('div');
      actions.className = 'loc-actions';
      if (!m.active) {
        const act = document.createElement('button');
        act.textContent = 'Activate';
        act.onclick = async () => {
          if (await this.api(`/api/maps/${m.id}/activate`, 'POST')) {
            App.toast(`Switched to “${m.name}”`);
            this.renderLocations();
          }
        };
        actions.appendChild(act);
      }
      const rename = document.createElement('button');
      rename.textContent = 'Rename';
      rename.onclick = async () => {
        const name = await App.modal(`Rename “${m.name}”`, m.name);
        if (name && await this.api(`/api/maps/${m.id}`, 'PUT', { name })) this.renderLocations();
      };
      const del = document.createElement('button');
      del.textContent = 'Delete';
      del.onclick = async () => {
        const sure = await App.modal(`Delete map “${m.name}” and all its locations? Type DELETE`, 'DELETE');
        if (sure !== 'DELETE') return;
        if (await this.api(`/api/maps/${m.id}`, 'DELETE')) {
          App.toast(`Deleted “${m.name}”`);
          this.renderLocations();
        }
      };
      actions.append(rename, del);
      li.append(span, actions);
      ul.appendChild(li);
    }
  },

  async addMap() {
    const name = await App.modal('Name the new map', 'e.g. Block B, First Floor');
    if (!name) return;
    const res = await this.api('/api/maps', 'POST', { name });
    if (res) {
      App.toast('Starting mapping for the new map…');
      setTimeout(() => location.reload(), 800);
    }
  },

  async changePin() {
    const input = document.getElementById('new-pin');
    const pin = input.value.trim();
    if (!/^\d{4,6}$/.test(pin)) { App.toast('PIN must be 4–6 digits'); return; }
    if (await this.api('/api/pin/change', 'POST', { pin })) {
      input.value = '';
      App.toast('PIN changed ✓');
    }
  },

  async factoryReset() {
    const sure = await App.modal('This deletes EVERYTHING. Type RESET to confirm', 'RESET');
    if (sure !== 'RESET') { if (sure) App.toast('Factory reset cancelled'); return; }
    if (await this.api('/api/factory_reset', 'POST')) {
      location.reload();
    }
  },
};
