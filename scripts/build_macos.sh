#!/usr/bin/env bash
# Build Pilgrim Garage for macOS (PyInstaller .app, unsigned). Run on macOS.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
if [ -z "${PYTHON:-}" ] && [ -x "$ROOT/.venv/bin/python" ]; then PY="$ROOT/.venv/bin/python"; else PY="${PYTHON:-python3}"; fi
ICON=()
if [ -f assets/icon.icns ]; then ICON=(--icon assets/icon.icns); fi
"$PY" -m PyInstaller --noconfirm --clean --windowed --name PilgrimGarage "${ICON[@]}" \
  --osx-bundle-identifier com.pilgrimgarage.app \
  --add-data "ui:ui" \
  --add-data "vendor/poc:vendor/poc" \
  --add-data "vendor/dl2-save-editor/IDs:vendor/dl2-save-editor/IDs" \
  --add-data "vendor/dl2-save-editor/samples:vendor/dl2-save-editor/samples" \
  --add-data "docs:docs" \
  --add-data "LICENSE:." --add-data "NOTICE:." --add-data "CREDITS.md:." \
  pilgrim_garage.py
cp README.md TESTING.md NOTICE CREDITS.md dist/ 2>/dev/null || true
if command -v codesign >/dev/null 2>&1; then
  echo "Note: the app is unsigned/ad-hoc. Open with right-click → Open on first launch; allow Local Network in Privacy & Security."
fi
echo "Built dist/PilgrimGarage.app (unsigned: right-click → Open; allow Local Network)"
