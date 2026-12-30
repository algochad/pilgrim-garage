#!/usr/bin/env bash
# Install the built Pilgrim Garage Linux app for the current user (no root, no admin rights).
# Installs the PyInstaller one-folder build to ~/.local/share/pilgrim-garage, links
# ~/.local/bin/pilgrim-garage, and adds a desktop entry + icon for the app launcher.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
if [ ! -x dist/PilgrimGarage/PilgrimGarage ]; then
  bash scripts/build_linux.sh
fi
PREFIX="${XDG_DATA_HOME:-$HOME/.local/share}"
APP="$PREFIX/pilgrim-garage"
BIN="$HOME/.local/bin"
ICONS="$PREFIX/icons/hicolor/256x256/apps"
APPS="$PREFIX/applications"
mkdir -p "$BIN" "$ICONS" "$APPS"
rm -rf "$APP"
cp -a dist/PilgrimGarage "$APP"
install -m 644 assets/icon.png "$ICONS/pilgrim-garage.png"
ln -sf "$APP/PilgrimGarage" "$BIN/pilgrim-garage"
cat > "$APPS/pilgrim-garage.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Pilgrim Garage
Comment=Dying Light 2 save editor for retail PS5 and PC
Exec=$APP/PilgrimGarage
Icon=pilgrim-garage
Terminal=false
Categories=Game;Utility;
StartupNotify=false
DESK
chmod 644 "$APPS/pilgrim-garage.desktop"
if command -v update-desktop-database >/dev/null 2>&1; then update-desktop-database "$APPS" >/dev/null 2>&1 || true; fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then gtk-update-icon-cache -q "$PREFIX/icons/hicolor" >/dev/null 2>&1 || true; fi
echo "Installed Pilgrim Garage:"
echo "  app:     $APP/PilgrimGarage"
echo "  command: $BIN/pilgrim-garage (add ~/.local/bin to PATH if needed)"
echo "  launcher: $APPS/pilgrim-garage.desktop"
echo "Run: pilgrim-garage        (or: $APP/PilgrimGarage --no-browser)"
