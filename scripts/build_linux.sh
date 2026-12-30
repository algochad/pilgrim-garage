#!/usr/bin/env bash
# Build Pilgrim Garage for Linux (PyInstaller one-folder + tar.gz). Run from anywhere.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
if [ -z "${PYTHON:-}" ] && [ -x "$ROOT/.venv/bin/python" ]; then PY="$ROOT/.venv/bin/python"; else PY="${PYTHON:-python3}"; fi
"$PY" -m PyInstaller --noconfirm --clean --name PilgrimGarage --onedir \
  --icon assets/icon.png \
  --add-data "ui:ui" \
  --add-data "vendor/poc:vendor/poc" \
  --add-data "vendor/dl2-save-editor/IDs:vendor/dl2-save-editor/IDs" \
  --add-data "vendor/dl2-save-editor/samples:vendor/dl2-save-editor/samples" \
  --add-data "docs:docs" \
  --add-data "assets:assets" \
  --add-data "scripts/allow_ports_linux.sh:scripts" \
  --add-data "scripts/allow_firewall_linux.sh:scripts" \
  --add-data "LICENSE:." --add-data "NOTICE:." --add-data "CREDITS.md:." \
  --collect-submodules cryptography --collect-submodules psutil \
  --hidden-import runpy \
  pilgrim_garage.py
cp README.md TESTING.md NOTICE CREDITS.md dist/PilgrimGarage/ 2>/dev/null || true
cat > dist/PilgrimGarage/pilgrim-garage.desktop <<DESK
[Desktop Entry]
Type=Application
Name=Pilgrim Garage
Comment=Dying Light 2 save editor for retail PS5 and PC
Exec=PilgrimGarage
Icon=assets/icon.png
Terminal=false
Categories=Game;Utility;
DESK
tar -C dist -czf dist/PilgrimGarage-linux-x64.tar.gz PilgrimGarage
echo "Built dist/PilgrimGarage and dist/PilgrimGarage-linux-x64.tar.gz"
