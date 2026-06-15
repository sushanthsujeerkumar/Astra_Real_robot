"""FastAPI app: REST + WebSocket bridge between the web GUI and ROS."""
import asyncio
import os
import secrets

from ament_index_python.packages import get_package_share_directory
from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import store as store_mod


class PinBody(BaseModel):
    pin: str


class NameBody(BaseModel):
    name: str


class SaveLocationBody(BaseModel):
    kind: str   # classrooms | docks
    name: str


class StepBody(BaseModel):
    step: str


class BatteryBody(BaseModel):
    percentage: float


class PoseBody(BaseModel):
    x: float
    y: float


class ReleaseBody(BaseModel):
    resume: str | None = None   # classroom name to continue to after release


def create_app(node, store, procs, dock_mgr, llm):
    app = FastAPI(title='Astra')
    clients: set = set()
    tokens: set = set()
    event_q: asyncio.Queue = asyncio.Queue()
    state_event = asyncio.Event()
    loop_holder = {}

    web_dir = os.path.join(get_package_share_directory('astra'), 'web')

    # ROS thread → asyncio notifications
    def on_state_change():
        loop = loop_holder.get('loop')
        if loop:
            loop.call_soon_threadsafe(state_event.set)
    node.on_state_change = on_state_change

    def push_event(msg: dict):
        """Broadcast a one-off event to all clients (thread-safe)."""
        loop = loop_holder.get('loop')
        if loop:
            loop.call_soon_threadsafe(event_q.put_nowait, msg)

    def announce(text: str):
        push_event({'type': 'announce', 'text': text})

    # ---------------- helpers ----------------
    def check_token(token):
        if not token or token not in tokens:
            raise HTTPException(status_code=401, detail='Admin PIN required')

    def wizard_active():
        w = store.config.get('wizard')
        return bool(w and w.get('active'))

    def state_payload():
        return {
            'setup_complete': store.config['setup_complete'],
            'wizard': store.config.get('wizard'),
            'active_map': store.config.get('active_map'),
            'maps': store.maps_summary(),
            'status': node.status_snapshot(),
            'battery': {'pct': node.battery_pct, 'charging': node.battery_charging},
            'locations': store.locations(),
            'pose': node.pose,
            'llm_online': llm.available(),
        }

    async def broadcast(msg: dict):
        dead = []
        for ws in clients:
            try:
                await ws.send_json(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            clients.discard(ws)

    def _switch_to_map(map_id: str):
        """(Re)start the nav stack on a map and seed AMCL from its last pose."""
        store.config['active_map'] = map_id
        store.save_config()
        procs.start_nav_stack(map_id)
        m = store.get_map(map_id)
        if m and m.get('last_pose'):
            node.publish_initial_pose_when_ready(m['last_pose'])

    # ---------------- REST: state & setup wizard ----------------
    @app.get('/api/state')
    async def get_state():
        return state_payload()

    @app.post('/api/setup/pin')
    async def setup_pin(body: PinBody):
        w = store.config.get('wizard') or {}
        if store.config.get('pin_hash') and w.get('step') != 'pin':
            raise HTTPException(400, 'PIN already set')
        if not (body.pin.isdigit() and 4 <= len(body.pin) <= 6):
            raise HTTPException(400, 'PIN must be 4-6 digits')
        store.set_pin(body.pin)
        map_id = store.add_map('Main Map')
        store.config['wizard'] = {'active': True, 'step': 'mapping',
                                  'map_id': map_id, 'first_run': True}
        store.save_config()
        return {'ok': True}

    @app.post('/api/setup/step')
    async def setup_step(body: StepBody):
        if body.step not in ('welcome', 'pin', 'mapping', 'classrooms', 'docks', 'done'):
            raise HTTPException(400, 'bad step')
        if not wizard_active():
            raise HTTPException(400, 'No setup in progress')
        store.config['wizard']['step'] = body.step
        store.save_config()
        return {'ok': True}

    @app.post('/api/setup/finish_mapping')
    async def finish_mapping():
        if not wizard_active():
            raise HTTPException(400, 'No setup in progress')
        map_id = store.config['wizard']['map_id']
        ok = await asyncio.to_thread(procs.save_map_image, map_id)
        if not ok:
            raise HTTPException(500, 'Map saving failed — is SLAM running and the map non-empty?')
        store.config['wizard']['step'] = 'classrooms'
        store.save_config()
        return {'ok': True}

    @app.post('/api/setup/save_location')
    async def save_location(body: SaveLocationBody):
        if body.kind not in ('classrooms', 'docks'):
            raise HTTPException(400, 'kind must be classrooms or docks')
        if not body.name.strip():
            raise HTTPException(400, 'name required')
        pose = node.pose
        if pose is None:
            raise HTTPException(500, 'Robot pose unknown (no map->base_link TF yet)')
        item = store.add_location(body.kind, body.name, pose['x'], pose['y'], pose['yaw'])
        if item is None:
            raise HTTPException(500, 'No map to save the location on')
        return {'ok': True, 'location': item}

    @app.post('/api/setup/complete')
    async def setup_complete():
        if not wizard_active():
            raise HTTPException(400, 'No setup in progress')
        map_id = store.config['wizard']['map_id']
        if not os.path.exists(store_mod.map_yaml(map_id)):
            raise HTTPException(400, 'No map saved yet')
        if node.pose:
            store.set_last_pose(node.pose)
        store.config['wizard'] = None
        store.config['setup_complete'] = True
        store.save_config()
        await asyncio.to_thread(_switch_to_map, map_id)
        return {'ok': True}

    # ---------------- REST: PIN / admin session ----------------
    @app.post('/api/pin/verify')
    async def pin_verify(body: PinBody):
        if not store.verify_pin(body.pin):
            raise HTTPException(401, 'Wrong PIN')
        token = secrets.token_urlsafe(16)
        tokens.add(token)
        return {'token': token}

    @app.post('/api/pin/change')
    async def pin_change(body: PinBody, x_astra_token: str = Header(None)):
        check_token(x_astra_token)
        if not (body.pin.isdigit() and 4 <= len(body.pin) <= 6):
            raise HTTPException(400, 'PIN must be 4-6 digits')
        store.set_pin(body.pin)
        return {'ok': True}

    # ---------------- REST: navigation ----------------
    @app.post('/api/nav')
    async def nav(body: NameBody):
        if wizard_active() or not store.config['setup_complete']:
            raise HTTPException(400, 'Navigation unavailable during setup')
        if node.estopped:
            raise HTTPException(400, 'Emergency stop is engaged')
        loc = store.find_classroom(body.name)
        if loc is None:
            raise HTTPException(404, 'Unknown classroom')
        if not _start_guidance(loc):
            raise HTTPException(500, 'Navigation unavailable (is Nav2 running?)')
        return {'ok': True}

    def _start_guidance(loc):
        node.set_charging(False)

        def done(success, target):
            if success:
                push_event({'type': 'arrived', 'target': target})
                announce(f"We've arrived at {target}! Have a great class. 😊")
            elif not node.estopped:
                announce(f"Sorry, I couldn't reach {target}. Please try again.")
        return node.navigate_to(loc['x'], loc['y'], loc['yaw'], loc['name'],
                                state='navigating', done_cb=done)

    @app.post('/api/nav/cancel')
    async def nav_cancel():
        node.cancel_navigation()
        return {'ok': True}

    @app.post('/api/chat/clear')
    async def chat_clear():
        """Fresh conversation for the next student (kiosk attract screen)."""
        llm.history.clear()
        return {'ok': True}

    # ---------------- REST: emergency stop ----------------
    @app.post('/api/estop')
    async def estop():
        node.estop_engage()
        return {'ok': True}

    @app.post('/api/estop/release')
    async def estop_release(body: ReleaseBody):
        node.estop_release()
        if body.resume:
            loc = store.find_classroom(body.resume)
            if loc and _start_guidance(loc):
                return {'ok': True, 'resumed': True}
            return {'ok': True, 'resumed': False}
        return {'ok': True}

    # ---------------- REST: maps (admin) ----------------
    @app.post('/api/maps')
    async def add_map(body: NameBody, x_astra_token: str = Header(None)):
        check_token(x_astra_token)
        if wizard_active():
            raise HTTPException(400, 'A setup is already in progress')
        if not body.name.strip():
            raise HTTPException(400, 'name required')
        node.cancel_navigation()
        node.set_charging(False)
        map_id = store.add_map(body.name)
        store.config['wizard'] = {'active': True, 'step': 'mapping',
                                  'map_id': map_id, 'first_run': False}
        store.save_config()
        await asyncio.to_thread(procs.start_mapping_stack)
        return {'ok': True, 'map_id': map_id}

    @app.post('/api/maps/wizard/cancel')
    async def cancel_map_wizard():
        w = store.config.get('wizard')
        if not (w and w.get('active') and not w.get('first_run')):
            raise HTTPException(400, 'No cancellable map setup in progress')
        store.delete_map(w['map_id'])
        store.config['wizard'] = None
        store.save_config()
        active = store.config.get('active_map')
        if active:
            await asyncio.to_thread(_switch_to_map, active)
        return {'ok': True}

    @app.post('/api/maps/{map_id}/activate')
    async def activate_map(map_id: str, x_astra_token: str = Header(None)):
        check_token(x_astra_token)
        if store.get_map(map_id) is None:
            raise HTTPException(404, 'Unknown map')
        if wizard_active():
            raise HTTPException(400, 'Finish the current setup first')
        node.cancel_navigation()
        await asyncio.to_thread(_switch_to_map, map_id)
        return {'ok': True}

    @app.put('/api/maps/{map_id}')
    async def rename_map(map_id: str, body: NameBody, x_astra_token: str = Header(None)):
        check_token(x_astra_token)
        if not store.rename_map(map_id, body.name):
            raise HTTPException(404, 'Unknown map')
        return {'ok': True}

    @app.delete('/api/maps/{map_id}')
    async def delete_map(map_id: str, x_astra_token: str = Header(None)):
        check_token(x_astra_token)
        if store.get_map(map_id) is None:
            raise HTTPException(404, 'Unknown map')
        if len(store.maps['maps']) <= 1:
            raise HTTPException(400, 'This is the only map — use Factory Reset instead')
        was_active = (map_id == store.config.get('active_map'))
        store.delete_map(map_id)
        if was_active:
            node.cancel_navigation()
            remaining = next(iter(store.maps['maps']))
            await asyncio.to_thread(_switch_to_map, remaining)
        return {'ok': True}

    # ---------------- REST: settings (admin) ----------------
    @app.put('/api/locations/{kind}/{name}')
    async def rename_location(kind: str, name: str, body: NameBody,
                              x_astra_token: str = Header(None)):
        check_token(x_astra_token)
        if not store.rename_location(kind, name, body.name):
            raise HTTPException(404, 'Not found')
        return {'ok': True}

    @app.delete('/api/locations/{kind}/{name}')
    async def delete_location(kind: str, name: str, x_astra_token: str = Header(None)):
        check_token(x_astra_token)
        if not store.remove_location(kind, name):
            raise HTTPException(404, 'Not found')
        return {'ok': True}

    @app.post('/api/battery')
    async def set_battery(body: BatteryBody, x_astra_token: str = Header(None)):
        check_token(x_astra_token)
        node.set_battery(body.percentage)
        return {'ok': True}

    @app.post('/api/relocalize')
    async def relocalize(x_astra_token: str = Header(None)):
        check_token(x_astra_token)
        if not store.config['setup_complete'] or wizard_active():
            raise HTTPException(400, 'Robot must be set up and running')
        if not node.relocalize(done_cb=lambda: announce(
                "I've re-checked my position on the map! 📍")):
            raise HTTPException(400, 'Cannot re-localize right now (busy or stopped)')
        return {'ok': True}

    @app.post('/api/set_pose')
    async def set_pose(body: PoseBody, x_astra_token: str = Header(None)):
        check_token(x_astra_token)
        if not store.config['setup_complete'] or wizard_active():
            raise HTTPException(400, 'Robot must be set up and running')
        if not node.set_pose_estimate(body.x, body.y, done_cb=lambda: announce(
                "Thanks! I know where I am now. 📍")):
            raise HTTPException(400, 'Cannot set position right now (busy or stopped)')
        return {'ok': True}

    @app.post('/api/factory_reset')
    async def factory_reset(x_astra_token: str = Header(None)):
        check_token(x_astra_token)
        node.cancel_navigation()
        node.estop_release()
        node.set_charging(False)
        store.factory_reset()
        llm.history.clear()
        tokens.clear()
        await asyncio.to_thread(procs.start_mapping_stack)
        return {'ok': True}

    # ---------------- WebSocket ----------------
    @app.websocket('/ws')
    async def ws_endpoint(ws: WebSocket):
        await ws.accept()
        clients.add(ws)
        last_map_version = -1
        last_path_version = -1
        try:
            await ws.send_json({'type': 'state', **state_payload()})
            snap = node.map_snapshot()
            if snap:
                await ws.send_json(snap)
                last_map_version = snap['version']

            async def reader():
                nonlocal last_map_version
                while True:
                    msg = await ws.receive_json()
                    t = msg.get('type')
                    if t == 'teleop':
                        node.teleop(msg.get('lin', 0.0), msg.get('ang', 0.0))
                    elif t == 'chat':
                        await handle_chat(ws, msg.get('text', ''))
                    elif t == 'request_map':
                        snap = node.map_snapshot()
                        if snap:
                            await ws.send_json(snap)
                            last_map_version = snap['version']

            async def writer():
                nonlocal last_map_version, last_path_version
                tick = 0
                while True:
                    await asyncio.sleep(0.2)
                    tick += 1
                    if node.pose:
                        await ws.send_json({'type': 'pose', **node.pose})
                    if node.path_version != last_path_version:
                        last_path_version = node.path_version
                        await ws.send_json(node.path_snapshot())
                    if tick % 5 == 0:  # 1 Hz
                        await ws.send_json({'type': 'battery',
                                            'pct': node.battery_pct,
                                            'charging': node.battery_charging})
                        await ws.send_json(node.status_snapshot())
                        if node.map_version != last_map_version:
                            snap = node.map_snapshot()
                            if snap:
                                await ws.send_json(snap)
                                last_map_version = snap['version']
                    if state_event.is_set():
                        state_event.clear()
                        await broadcast(node.status_snapshot())

            await asyncio.gather(reader(), writer())
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            clients.discard(ws)

    async def handle_chat(ws: WebSocket, text: str):
        text = (text or '').strip()
        if not text:
            return
        intent, reply = await asyncio.to_thread(
            llm.handle, text, store.locations()['classrooms'])
        if intent and intent['action'] == 'navigate':
            if node.estopped:
                reply = ("I'm currently emergency-stopped. Please press Resume "
                         "first, then I'll gladly guide you!")
            elif not _start_guidance(intent['target']):
                reply = ("I'd love to take you to "
                         f"{intent['target']['name']}, but my navigation system "
                         "isn't ready yet — give me a moment and ask again! 🔄")
        if reply:
            await ws.send_json({'type': 'chat_token', 'text': reply})
            await ws.send_json({'type': 'chat_done'})
            return
        gen = llm.stream_chat(text, store.locations()['classrooms'])
        while True:
            tok = await asyncio.to_thread(next, gen, None)
            if tok is None:
                break
            await ws.send_json({'type': 'chat_token', 'text': tok})
        await ws.send_json({'type': 'chat_done'})

    # ---------------- background event pump ----------------
    @app.on_event('startup')
    async def startup():
        loop_holder['loop'] = asyncio.get_running_loop()

        async def pump():
            while True:
                msg = await event_q.get()
                await broadcast(msg)
        asyncio.create_task(pump())

    # ---------------- static frontend ----------------
    @app.get('/')
    async def index():
        return FileResponse(os.path.join(web_dir, 'index.html'))

    app.mount('/', StaticFiles(directory=web_dir, follow_symlink=True), name='web')

    return app
