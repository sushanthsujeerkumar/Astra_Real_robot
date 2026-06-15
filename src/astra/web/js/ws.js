/* WebSocket wrapper with auto-reconnect and typed message dispatch. */
const WS = {
  sock: null,
  handlers: {},          // type -> [fn]
  _queue: [],

  on(type, fn) {
    (this.handlers[type] = this.handlers[type] || []).push(fn);
  },

  send(obj) {
    if (this.sock && this.sock.readyState === WebSocket.OPEN) {
      this.sock.send(JSON.stringify(obj));
    } else {
      this._queue.push(obj);
    }
  },

  connect() {
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    this.sock = new WebSocket(`${proto}://${location.host}/ws`);

    this.sock.onopen = () => {
      while (this._queue.length) this.sock.send(JSON.stringify(this._queue.shift()));
      (this.handlers['_open'] || []).forEach(fn => fn());
    };
    this.sock.onmessage = (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch { return; }
      (this.handlers[msg.type] || []).forEach(fn => fn(msg));
    };
    this.sock.onclose = () => setTimeout(() => this.connect(), 1500);
    this.sock.onerror = () => this.sock.close();
  },
};
