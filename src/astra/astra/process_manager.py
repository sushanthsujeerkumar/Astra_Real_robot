"""Manages the dynamic ROS launch processes (mapping stack vs nav stack).

The master launch (astra.launch.py) starts only the static layer (sim/robot,
battery, backend, kiosk). The backend uses this manager to run whichever
stack matches the current setup state, and to switch between them at runtime
without the user restarting anything.
"""
import os
import signal
import subprocess
import threading
import time

from . import store


class ProcessManager:
    def __init__(self, use_sim_time: bool, logger):
        self.use_sim_time = use_sim_time
        self.logger = logger
        self._procs = {}
        self._lock = threading.Lock()

    # ---------------- low level ----------------
    def _spawn(self, name: str, cmd: list):
        self.stop(name)
        self.logger.info(f'Starting [{name}]: {" ".join(cmd)}')
        os.makedirs(store.LOGS_DIR, exist_ok=True)
        logfile = open(os.path.join(store.LOGS_DIR, f'{name}.log'), 'w')
        proc = subprocess.Popen(cmd, start_new_session=True,
                                stdout=logfile, stderr=subprocess.STDOUT)
        with self._lock:
            self._procs[name] = proc

    def stop(self, name: str, timeout=10.0):
        with self._lock:
            proc = self._procs.pop(name, None)
        if proc is None or proc.poll() is not None:
            return
        self.logger.info(f'Stopping [{name}] (pid {proc.pid})')
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGINT)
            deadline = time.time() + timeout
            while time.time() < deadline and proc.poll() is None:
                time.sleep(0.2)
            if proc.poll() is None:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                proc.wait(timeout=5)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            pass

    def stop_all(self):
        for name in list(self._procs.keys()):
            self.stop(name)

    def running(self, name: str) -> bool:
        proc = self._procs.get(name)
        return proc is not None and proc.poll() is None

    # ---------------- stacks ----------------
    def start_mapping_stack(self):
        """slam_toolbox in mapping mode (default dockbot params)."""
        self.stop('nav')
        self._spawn('mapping', [
            'ros2', 'launch', 'dockbot', 'online_async_launch.py',
            f'use_sim_time:={str(self.use_sim_time).lower()}',
        ])

    def start_nav_stack(self, map_id: str):
        """AMCL + map_server localization on the given map + full Nav2."""
        self.stop('mapping')
        self._spawn('nav', [
            'ros2', 'launch', 'astra', 'nav_stack.launch.py',
            f'use_sim_time:={str(self.use_sim_time).lower()}',
            f'map:={store.map_yaml(map_id)}',
        ])

    def save_map_image(self, map_id: str, timeout=30.0) -> bool:
        """Save pgm/yaml with nav2 map_saver_cli (slam_toolbox must be publishing /map)."""
        cmd = ['ros2', 'run', 'nav2_map_server', 'map_saver_cli',
               '-f', store.map_basename(map_id)]
        if self.use_sim_time:
            cmd += ['--ros-args', '-p', 'use_sim_time:=true']
        try:
            res = subprocess.run(cmd, timeout=timeout,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            ok = res.returncode == 0 and os.path.exists(store.map_yaml(map_id))
            if not ok:
                self.logger.error(f'map_saver_cli failed: {res.stdout.decode()[-500:]}')
            return ok
        except subprocess.TimeoutExpired:
            self.logger.error('map_saver_cli timed out')
            return False
