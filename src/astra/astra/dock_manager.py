"""Auto-docking: when battery drops below threshold, send the robot to the
nearest saved charging dock; mark 'charging' on arrival so the (sim) battery
recharges. Leaves charging state when a new navigation goal starts."""
import math
import threading
import time

LOW_BATTERY = 20.0
RESUME_BATTERY = 90.0


class DockManager:
    def __init__(self, node, store, logger):
        self.node = node
        self.store = store
        self.logger = logger
        self._active = False
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        self._thread.start()

    def _loop(self):
        while True:
            time.sleep(2.0)
            try:
                self._check()
            except Exception as e:
                self.logger.error(f'dock manager error: {e}')

    def _check(self):
        if not self.store.config.get('setup_complete'):
            return
        if self.node.estopped or self.node.nav_state == 'relocalizing' \
                or (self.store.config.get('wizard') or {}).get('active'):
            return
        pct = self.node.battery_pct
        if pct is None:
            return

        if self.node.nav_state == 'charging':
            if pct >= RESUME_BATTERY:
                self.node.set_charging(False)
                self.node.nav_state = 'idle'
                self.node.nav_target = None
                self.node._notify()
                self.logger.info('Battery recharged, back to idle')
            return

        if pct < LOW_BATTERY and self.node.nav_state != 'returning_to_dock':
            self.go_to_nearest_dock()

    def nearest_dock(self):
        docks = self.store.locations()['docks']
        pose = self.node.pose
        if not docks or pose is None:
            return None
        return min(docks, key=lambda d: math.hypot(d['x'] - pose['x'],
                                                   d['y'] - pose['y']))

    def go_to_nearest_dock(self) -> bool:
        dock = self.nearest_dock()
        if dock is None:
            self.logger.warn('Low battery but no dock saved / no pose')
            return False
        self.logger.info(f'Battery low — returning to dock "{dock["name"]}"')
        self.node.cancel_navigation()
        return self.node.navigate_to(dock['x'], dock['y'], dock['yaw'],
                                     dock['name'], state='returning_to_dock',
                                     done_cb=self._arrived)

    def _arrived(self, success: bool, target):
        if success:
            self.node.nav_state = 'charging'
            self.node.nav_target = target
            self.node.set_charging(True)
            self.node._notify()
            self.logger.info(f'Docked at "{target}", charging')
        else:
            self.logger.warn('Failed to reach dock, will retry on next check')
