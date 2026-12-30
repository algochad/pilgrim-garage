#!/usr/bin/env bash
# Install the built Tauri desktop app for the current user (no root, no admin rights).
# Installs to ~/.local/lib/pilgrim-garage, links ~/.local/bin/pilgrim-garage, and adds a
# desktop entry + icon for the app launcher. User data stays in ~/.local/share/pilgrim-garage.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
if [ ! -x dist/PilgrimGarageDesktop/PilgrimGarage ]; then
  bash scripts/build_tauri.sh
fi
PREFIX="${XDG_DATA_HOME:-$HOME/.local/share}"
APP="$HOME/.local/lib/pilgrim-garage"
DATA="$PREFIX/pilgrim-garage"
BIN="$HOME/.local/bin"
ICONS="$PREFIX/icons/hicolor/256x256/apps"
APPS="$PREFIX/applications"
mkdir -p "$BIN" "$ICONS" "$APPS" "$APP/resources"
rm -rf "$APP/resources"
mkdir -p "$APP/resources"
cp dist/PilgrimGarageDesktop/PilgrimGarage "$APP/pilgrim-garage-desktop"
cp dist/PilgrimGarageDesktop/resources/PilgrimGarage "$APP/resources/PilgrimGarage"
chmod +x "$APP/pilgrim-garage-desktop" "$APP/resources/PilgrimGarage"
# Remove obsolete plain-PyInstaller app files from earlier installs (never user data).
rm -rf "$APP/PilgrimGarage" "$APP/_internal" "$APP/README.md" "$APP/TESTING.md" "$APP/NOTICE" "$APP/CREDITS.md" "$APP/pilgrim-garage.desktop"
# keep helper scripts available for the firewall/ports guidance
mkdir -p "$APP/scripts"
cp scripts/allow_ports_linux.sh "$APP/scripts/allow_ports_linux.sh" 2>/dev/null || true
cp scripts/allow_firewall_linux.sh "$APP/scripts/allow_firewall_linux.sh" 2>/dev/null || true
chmod +x "$APP/scripts/"*.sh 2>/dev/null || true
# Move old app files out of the data folder if an older build put them there; never touch user data.
if [ -d "$DATA" ]; then
  for f in PilgrimGarage _internal README.md TESTING.md NOTICE CREDITS.md pilgrim-garage.desktop assets; do
    if [ -e "$DATA/$f" ]; then
      if ! pgrep -f "$DATA/PilgrimGarage" >/dev/null 2>&1; then rm -rf "$DATA/$f"; fi
    fi
  done
fi
install -m 644 assets/icon.png "$ICONS/pilgrim-garage.png"
ln -sf "$APP/pilgrim-garage-desktop" "$BIN/pilgrim-garage"
cat > "$APPS/pilgrim-garage.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Pilgrim Garage
Comment=Dying Light save editor (PS5 / PS4 / PC)
Exec=$APP/pilgrim-garage-desktop
Icon=pilgrim-garage
Terminal=false
Categories=Game;Utility;
StartupNotify=true
StartupWMClass=com.pilgrimgarage.desktop
DESK
chmod 644 "$APPS/pilgrim-garage.desktop"
if command -v update-desktop-database >/dev/null 2>&1; then update-desktop-database "$APPS" >/dev/null 2>&1 || true; fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then gtk-update-icon-cache -q "$PREFIX/icons/hicolor" >/dev/null 2>&1 || true; fi
echo "Installed Pilgrim Garage (Tauri desktop):"
echo "  app:      $APP/pilgrim-garage-desktop"
echo "  backend:  $APP/resources/PilgrimGarage"
echo "  command:  $BIN/pilgrim-garage"
echo "  launcher: $APPS/pilgrim-garage.desktop"
echo "Run: pilgrim-garage"
