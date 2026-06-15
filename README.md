# 🤖 Astra — University Guide Robot

A ROS2 Humble robot that maps a university, learns classroom locations, guides
students through a touch-friendly web GUI, chats using a local LLM (Ollama),
and returns to its charging dock automatically when the battery is low.

| | |
|---|---|
| Robot base | `dockbot` package — diff drive, lidar, camera (Gazebo sim + real hardware) |
| Brain & GUI | `astra` package — FastAPI backend, web kiosk UI, LLM, auto-docking |
| Target hardware | Raspberry Pi 4 + 7" touchscreen + RPLidar + encoder motors |
| LLM | `llama3.2:1b` via Ollama at `localhost:11434` |

## 🚀 Run everything with one command

```bash
./start_astra.sh            # simulation (Gazebo)
./start_astra.sh real       # real robot (Pi + RPLidar)
```

This starts Gazebo (or the real robot drivers), the simulated battery, the
Astra backend, SLAM **or** AMCL+Nav2 (chosen automatically from setup state),
Ollama, and opens the GUI fullscreen in Chrome kiosk mode.

Equivalent manual command: `ros2 launch astra astra.launch.py [mode:=real] [kiosk:=false] [port:=8080]`
GUI is at <http://localhost:8080>.

## ✨ First-time setup (in the GUI)

1. **Welcome** — animated intro
2. **Admin PIN** — 4–6 digits, protects Settings
3. **Mapping** — drive the robot (on-screen D-pad, keyboard WASD/arrows, or joystick)
   while watching the live map; press **Finish Mapping**
4. **Classrooms** — drive to each classroom, **Save Classroom**, name it (e.g. `102`)
5. **Charging points** — same, for docks
6. **Done** — Astra switches itself from SLAM to AMCL + Nav2, no restart needed

Setup state persists in `~/.astra/` (config, locations, maps, logs). Next boot
goes straight to the dashboard and re-localizes from the last known pose.

## 🎨 Theme

Dark liquid-glass cockpit everywhere maps matter (wizard, dashboard, trip,
settings) — bright walls on dark floor for maximum map contrast. The welcome,
setup-complete and arrival celebration screens stay light. Chat text defaults
to 20px with an A / A+ / A++ size toggle in Settings.

## 💬 Dashboard

- Chat with Astra (identity + rules enforced in the system prompt)
- "take me to 102" → full-screen **Uber-style trip view**: live route line,
  distance + ETA, destination pin — locked until arrival, then an arrival
  celebration screen
- **EMERGENCY STOP** — giant red button on the trip screen (and floating on the
  dashboard during dock returns). Freezes the robot instantly via a top-priority
  zero-velocity channel; tap *Resume Trip* or *Release & End Trip* to continue.
  ⚠️ Software-level stop — the real robot still needs a hardware kill switch.
- Unknown room → politely points the student to the university map app
- **Trip progress** — % bar fills as the robot approaches; arrival plays a chime
- **Dock returns use the trip screen too** — "🔋 Returning to charge at dock1"
  full-screen with route line, distance/ETA and the Emergency Stop
- **Joystick (PS4 DualShock, Bluetooth)** — hold **L2** (deadman) + left stick
  to drive during mapping; hold **R2** for turbo. Highest priority after e-stop.
- **"Where am I?" 🗺️** — live map popup with the robot, classrooms and docks
- **Idle attract screen** — after 2 min idle, "Hi! 👋 Tap to ask me anything";
  also clears the previous student's chat (GUI + LLM memory) for privacy
- Battery ring + live status (idle / guiding / returning to dock / charging / stopped)
- Battery < 20% → cancels everything and drives to the **nearest** saved dock,
  charges, then returns to idle

## ⚙️ Settings (PIN protected)

- **Maps** — Astra supports multiple maps (e.g. *Ground Floor*, *Block B*), each
  with its own classrooms and docks. *Add new map* runs the mapping wizard for a
  new area; *Activate* switches which map the robot navigates with; per-map
  *Rename*/*Delete*. The last remaining map can't be deleted.
- **Robot position** — if the robot ever looks lost: *Set position on map*
  (tap its real location — most reliable) or *Auto re-localize* (AMCL global
  init + spin; works best near distinctive areas, can pick the wrong twin spot
  in symmetric buildings). In simulation, restarts are already consistent:
  Gazebo respawns the robot at its last saved pose so it always matches the GUI.
- Rename/delete classrooms and docks (on the active map)
- Simulated battery slider (drop below 20% to demo auto-docking), change PIN
- **Factory Reset** — deletes EVERYTHING (all maps, locations, PIN, chat memory)
  and restarts setup from the Welcome screen.

## 🗂 Layout

```
src/dockbot/      robot base: URDF, Gazebo, ros2_control, SLAM/Nav2 launch+config
src/astra/
  astra/          backend.py (entry), api.py (REST+WS), ros_interface.py (ROS node),
                  process_manager.py (SLAM↔Nav2 switching), llm.py (Ollama + intents),
                  dock_manager.py (auto-dock), battery_sim.py, store.py (~/.astra)
  web/            the GUI (vanilla HTML/CSS/JS, no build step)
  launch/         astra.launch.py (master), nav_stack.launch.py (AMCL+Nav2)
```

## 🤖 Building the real robot

See **ASTRA_Robot_Setup_Guide.docx** (workspace root) — full hardware wiring
(Raspberry Pi 4 / Jetson Orin Nano + Arduino Nano + L298N + RPLidar A1 +
7" touchscreen), Arduino firmware, robot software install, startup, and
laptop monitoring (RViz / sim-vs-real). Real mode (`./start_astra.sh real`)
never starts Gazebo — `dockbot/launch/launch_robot.launch.py` brings up
ros2_control + twist_mux instead.

## 🔧 Setup on a new machine (e.g. the Pi)

```bash
sudo apt install ros-humble-slam-toolbox ros-humble-navigation2 \
                 ros-humble-nav2-bringup ros-humble-twist-mux
pip install -r src/astra/requirements.txt     # fastapi, uvicorn, requests
curl -fsSL https://ollama.com/install.sh | sh && ollama pull llama3.2:1b
colcon build --symlink-install
```

## 🐞 Debugging

- Managed stack logs: `~/.astra/logs/mapping.log` and `~/.astra/logs/nav.log`
- Reset everything: stop, then `rm -rf ~/.astra`
- Note: slam_toolbox posegraph serialization is broken in the installed
  2.6.10 build ("output stream error"), which is why Astra localizes with
  AMCL + the saved `~/.astra/maps/university_map.yaml` instead.
