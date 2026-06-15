/* Uber-style full-screen trip view + emergency stop handling. */
const Trip = {
  mapView: null,
  active: false,
  mode: null,           // 'navigating' | 'returning_to_dock'
  lastTarget: null,     // classroom of the current/last student trip (for resume)
  maxDist: 0,           // longest distance seen this trip → progress %
  _arriveTimer: null,

  init() {
    this.mapView = new MapView(document.getElementById('map-canvas-trip'));

    WS.on('map', m => this.mapView.setMap(m));
    WS.on('pose', p => this.mapView.setPose(p));
    WS.on('path', m => this.mapView.setPath(m.points));
    WS.on('status', s => this.onStatus(s));
    WS.on('arrived', m => this.onArrived(m.target));

    document.getElementById('btn-estop-trip').onclick = () => this.estop();
    document.getElementById('btn-estop-resume').onclick = () => this.release(true);
    document.getElementById('btn-estop-end').onclick = () => this.release(false);
    document.getElementById('btn-arrived-done').onclick = () => this.dismissArrived();
  },

  // ---------- status routing ----------
  onStatus(s) {
    document.getElementById('estop-overlay').classList.toggle('hidden', !s.estopped);
    if (s.estopped) {
      document.getElementById('btn-estop-resume').classList.toggle('hidden', !this.lastTarget);
      return;
    }

    if (s.state === 'navigating' || s.state === 'returning_to_dock') {
      if (s.state === 'navigating') this.lastTarget = s.target;
      this.show(s);
    } else if (this.active) {
      // trip ended: charging / idle (classroom arrival handled via 'arrived')
      this.hide();
      if (s.state === 'charging') App.toast('Docked — charging ⚡');
    }
  },

  show(s) {
    if (!this.active || this.mode !== s.state) {
      this.active = true;
      this.mode = s.state;
      this.maxDist = 0;
      App.show('trip');

      const docking = s.state === 'returning_to_dock';
      document.getElementById('trip-label').textContent =
        docking ? '🔋 RETURNING TO CHARGE AT' : 'GUIDING YOU TO';
      document.getElementById('trip-hint').textContent = docking
        ? "My battery is low — I'm heading to my charging dock. Back soon!"
        : 'Please follow me — I know the way! 🤖';

      const locs = App.state?.locations || { classrooms: [], docks: [] };
      const pool = docking ? locs.docks : locs.classrooms;
      const loc = pool.find(r => r.name === s.target);
      this.mapView.setDestination(loc ? { x: loc.x, y: loc.y, name: loc.name } : null);
      WS.send({ type: 'request_map' });
    }
    document.getElementById('trip-dest').textContent = s.target || '';
    document.getElementById('trip-dist').textContent =
      s.distance_remaining != null ? `${s.distance_remaining.toFixed(1)} m` : '--';
    document.getElementById('trip-eta').textContent = this.fmtEta(s.eta_seconds);

    if (s.distance_remaining != null) {
      this.maxDist = Math.max(this.maxDist, s.distance_remaining);
      const pct = this.maxDist > 0.3
        ? Math.max(0, Math.min(100, Math.round((1 - s.distance_remaining / this.maxDist) * 100)))
        : 0;
      document.getElementById('trip-pct').textContent = `${pct}%`;
      document.getElementById('trip-progress-fill').style.width = `${pct}%`;
    }
  },

  hide() {
    this.active = false;
    this.mode = null;
    this.mapView.setPath([]);
    this.mapView.setDestination(null);
    if (App.current === 'trip') App.show('dashboard');
  },

  fmtEta(sec) {
    if (sec == null || sec <= 0) return '--';
    if (sec < 60) return `${sec} s`;
    return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')} min`;
  },

  // ---------- arrival ----------
  onArrived(target) {
    this.active = false;
    this.mode = null;
    this.lastTarget = null;
    this.mapView.setPath([]);
    this.mapView.setDestination(null);
    document.getElementById('trip-progress-fill').style.width = '100%';
    document.getElementById('arrived-dest').textContent = target;
    App.show('arrived');
    Confetti.burst('confetti-arrived');
    Chime.play();
    clearTimeout(this._arriveTimer);
    this._arriveTimer = setTimeout(() => this.dismissArrived(), 8000);
  },

  dismissArrived() {
    clearTimeout(this._arriveTimer);
    if (App.current === 'arrived') App.show('dashboard');
  },

  // ---------- emergency stop ----------
  async estop() {
    await App.api('/api/estop');
  },

  async release(resume) {
    const body = resume && this.lastTarget ? { resume: this.lastTarget } : {};
    const res = await App.api('/api/estop/release', body);
    document.getElementById('estop-overlay').classList.add('hidden');
    if (!(res && res.resumed)) {
      this.lastTarget = null;
      this.hide();
      App.toast(resume ? 'Could not resume the trip' : 'Trip ended');
    }
  },
};
