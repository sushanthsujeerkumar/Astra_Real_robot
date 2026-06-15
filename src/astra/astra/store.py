"""Persistent storage for Astra in ~/.astra (config, maps with their locations)."""
import hashlib
import json
import os
import re
import secrets
import shutil
import threading

ASTRA_DIR = os.path.expanduser('~/.astra')
MAPS_DIR = os.path.join(ASTRA_DIR, 'maps')
LOGS_DIR = os.path.join(ASTRA_DIR, 'logs')
CONFIG_FILE = os.path.join(ASTRA_DIR, 'config.json')
MAPS_FILE = os.path.join(ASTRA_DIR, 'maps.json')

DEFAULT_CONFIG = {
    'setup_complete': False,
    'active_map': None,
    # wizard: None when not running, else
    # {'active': True, 'step': welcome|pin|mapping|classrooms|docks|done,
    #  'map_id': str|None, 'first_run': bool}
    'wizard': {'active': True, 'step': 'welcome', 'map_id': None, 'first_run': True},
    'pin_salt': None,
    'pin_hash': None,
    'battery': {'drain_rate': 0.05, 'charge_rate': 1.0},  # %/s
}

DEFAULT_MAPS = {'maps': {}}

_lock = threading.Lock()


def _ensure_dirs():
    for d in (ASTRA_DIR, MAPS_DIR, LOGS_DIR):
        os.makedirs(d, exist_ok=True)


def _load(path, default):
    if os.path.exists(path):
        try:
            with open(path) as f:
                data = json.load(f)
            merged = json.loads(json.dumps(default))
            merged.update(data)
            return merged
        except (json.JSONDecodeError, OSError):
            pass
    return json.loads(json.dumps(default))


def _save(path, data):
    _ensure_dirs()
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def map_yaml(map_id: str) -> str:
    return os.path.join(MAPS_DIR, map_id + '.yaml')


def map_basename(map_id: str) -> str:
    return os.path.join(MAPS_DIR, map_id)


class Store:
    def __init__(self):
        _ensure_dirs()
        self.config = _load(CONFIG_FILE, DEFAULT_CONFIG)
        self.maps = _load(MAPS_FILE, DEFAULT_MAPS)

    # ---------- persistence ----------
    def save_config(self):
        with _lock:
            _save(CONFIG_FILE, self.config)

    def save_maps(self):
        with _lock:
            _save(MAPS_FILE, self.maps)

    # ---------- PIN ----------
    @staticmethod
    def _hash_pin(pin: str, salt: str) -> str:
        return hashlib.pbkdf2_hmac('sha256', pin.encode(), bytes.fromhex(salt), 100000).hex()

    def set_pin(self, pin: str):
        salt = secrets.token_hex(16)
        self.config['pin_salt'] = salt
        self.config['pin_hash'] = self._hash_pin(pin, salt)
        self.save_config()

    def verify_pin(self, pin: str) -> bool:
        if not self.config.get('pin_hash'):
            return False
        return secrets.compare_digest(
            self._hash_pin(pin, self.config['pin_salt']), self.config['pin_hash'])

    # ---------- maps ----------
    def add_map(self, name: str) -> str:
        name = name.strip() or 'Map'
        base = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-') or 'map'
        map_id = base
        n = 2
        while map_id in self.maps['maps']:
            map_id = f'{base}-{n}'
            n += 1
        self.maps['maps'][map_id] = {
            'name': name, 'classrooms': [], 'docks': [], 'last_pose': None}
        self.save_maps()
        return map_id

    def get_map(self, map_id):
        return self.maps['maps'].get(map_id)

    def active_map(self):
        return self.maps['maps'].get(self.config.get('active_map') or '')

    def wizard_map(self):
        w = self.config.get('wizard')
        if w and w.get('map_id'):
            return self.maps['maps'].get(w['map_id'])
        return None

    def current_map(self):
        """Map being worked on: the wizard's map during setup, else the active map."""
        return self.wizard_map() or self.active_map()

    def rename_map(self, map_id: str, name: str) -> bool:
        m = self.get_map(map_id)
        if not m or not name.strip():
            return False
        m['name'] = name.strip()
        self.save_maps()
        return True

    def delete_map(self, map_id: str) -> bool:
        if map_id not in self.maps['maps']:
            return False
        del self.maps['maps'][map_id]
        self.save_maps()
        for ext in ('.yaml', '.pgm'):
            try:
                os.remove(os.path.join(MAPS_DIR, map_id + ext))
            except OSError:
                pass
        return True

    def maps_summary(self):
        return [{'id': mid, 'name': m['name'],
                 'classrooms': len(m['classrooms']), 'docks': len(m['docks']),
                 'active': mid == self.config.get('active_map')}
                for mid, m in self.maps['maps'].items()]

    # ---------- locations (on the current map) ----------
    def add_location(self, kind: str, name: str, x: float, y: float, yaw: float):
        m = self.current_map()
        if m is None:
            return None
        items = m[kind]
        name = name.strip()
        for it in items:
            if it['name'].lower() == name.lower():
                it.update(x=x, y=y, yaw=yaw)
                self.save_maps()
                return it
        item = {'name': name, 'x': x, 'y': y, 'yaw': yaw}
        items.append(item)
        self.save_maps()
        return item

    def remove_location(self, kind: str, name: str) -> bool:
        m = self.current_map()
        if m is None:
            return False
        before = len(m[kind])
        m[kind] = [it for it in m[kind] if it['name'].lower() != name.lower()]
        self.save_maps()
        return len(m[kind]) < before

    def rename_location(self, kind: str, old: str, new: str) -> bool:
        m = self.current_map()
        if m is None:
            return False
        for it in m[kind]:
            if it['name'].lower() == old.lower():
                it['name'] = new.strip()
                self.save_maps()
                return True
        return False

    def locations(self):
        m = self.current_map()
        if m is None:
            return {'classrooms': [], 'docks': []}
        return {'classrooms': m['classrooms'], 'docks': m['docks']}

    def find_classroom(self, name: str):
        for it in self.locations()['classrooms']:
            if it['name'].lower() == name.strip().lower():
                return it
        return None

    # ---------- pose memory ----------
    def set_last_pose(self, pose):
        m = self.current_map()
        if m is not None:
            m['last_pose'] = pose
            self.save_maps()

    def last_pose(self):
        m = self.active_map()
        return m.get('last_pose') if m else None

    # ---------- factory reset ----------
    def factory_reset(self):
        """Delete EVERYTHING (maps, locations, PIN, logs) — like a brand-new robot."""
        shutil.rmtree(ASTRA_DIR, ignore_errors=True)
        _ensure_dirs()
        self.config = json.loads(json.dumps(DEFAULT_CONFIG))
        self.maps = json.loads(json.dumps(DEFAULT_MAPS))
        self.save_config()
        self.save_maps()
