#!/usr/bin/env bash
# Build the Tauri desktop application (Linux): bundles the Python save engine as a
# one-file sidecar and compiles the Rust/Tauri shell around it.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
if [ -z "${PYTHON:-}" ] && [ -x "$ROOT/.venv/bin/python" ]; then PY="$ROOT/.venv/bin/python"; else PY="${PYTHON:-python3}"; fi

echo "[1/3] Building Python save engine sidecar (one-file)…"
rm -rf dist/tauri dist/tauri-work
"$PY" -m PyInstaller --noconfirm --clean --onefile --name PilgrimGarage \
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
  --distpath dist/tauri --workpath build/tauri \
  pilgrim_garage.py >/dev/null
mkdir -p src-tauri/resources
cp dist/tauri/PilgrimGarage src-tauri/resources/PilgrimGarage
chmod +x src-tauri/resources/PilgrimGarage

echo "[2/3] Compiling Tauri shell (release)…"
# make sure tauri-build picks up the fresh resource + UI config
touch src-tauri/src/main.rs
cargo build --release --manifest-path src-tauri/Cargo.toml

echo "[3/3] Staging desktop bundle…"
rm -rf dist/PilgrimGarageDesktop
mkdir -p dist/PilgrimGarageDesktop/resources
cp src-tauri/target/release/pilgrim-garage-desktop dist/PilgrimGarageDesktop/PilgrimGarage
cp src-tauri/resources/PilgrimGarage dist/PilgrimGarageDesktop/resources/PilgrimGarage
chmod +x dist/PilgrimGarageDesktop/PilgrimGarage dist/PilgrimGarageDesktop/resources/PilgrimGarage
echo "Built dist/PilgrimGarageDesktop/PilgrimGarage (Tauri)"
