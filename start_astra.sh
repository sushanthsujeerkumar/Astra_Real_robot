#!/bin/bash
# ─── Astra University Guide Robot — single-command start ───
#   ./start_astra.sh          → real robot (Pi 4 + RPLidar)   [default on the Pi]
#   ./start_astra.sh sim      → simulation (Gazebo, dev laptop only)
set -e
cd "$(dirname "$0")"

MODE="${1:-real}"

source /opt/ros/humble/setup.bash
source install/setup.bash

# start ollama in the background if not already serving (chat is
# unavailable but the robot still runs if ollama isn't installed)
if command -v ollama >/dev/null 2>&1; then
    if ! curl -s http://localhost:11434/api/tags >/dev/null 2>&1; then
        echo "[astra] starting ollama..."
        (ollama serve >/dev/null 2>&1 &) || true
        sleep 2
    fi
    # make sure the model is pulled (no-op if present)
    ollama list 2>/dev/null | grep -q "llama3.2:1b" || ollama pull llama3.2:1b || true
else
    echo "[astra] WARNING: ollama not installed — chat will be unavailable"
fi

IP=$(hostname -I | awk '{print $1}')
echo "[astra] launching (mode: $MODE)..."
echo "[astra] GUI on this screen:  http://localhost:8080"
echo "[astra] GUI from your laptop: http://${IP}:8080  (or http://$(hostname).local:8080)"
exec ros2 launch astra astra.launch.py mode:="$MODE"
