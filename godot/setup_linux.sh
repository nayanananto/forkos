#!/usr/bin/env bash
# Run from Linux, including WSL, alongside the existing ForkOS checkout.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
dest="$HOME/.local/share/forkos-tps"
src="$root/.forkos/tps-demo"
engine=Godot_v4.7-stable_linux.x86_64
hash=b639ca9c1ddea39bb3df89bd5283a51ca6047467abe6b25e9436566f2b2082ede633025073989ecf39c7d5d3c2493d80ea13e3af6dd5e261bbf89e462d6d2214
test -f "$src/project.godot" || { echo "Missing local TPS project in $src"; exit 1; }
mkdir -p "$dest"
cd "$dest"
if [[ ! -f engine.zip ]] || ! echo "$hash  engine.zip" | sha512sum --status -c -; then
  curl -fsSL --retry 2 'https://github.com/godotengine/godot-builds/releases/download/4.7-stable/Godot_v4.7-stable_linux.x86_64.zip' -o engine.part
  echo "$hash  engine.part" | sha512sum -c -
  mv engine.part engine.zip
fi
unzip -oq engine.zip "$engine"
chmod +x "$engine"
"./$engine" --version
if [[ ! -f tps-demo/project.godot ]]; then
  echo "Copying TPS source from $src"
  mkdir -p tps-copy
  tar -C "$src" --exclude=.git --exclude=.godot -cf - . | tar -C tps-copy -xf -
  mv -T tps-copy tps-demo
fi
cp "$root/godot/forkos_lab.gd" "$root/godot/forkos_lab.tscn" tps-demo/
echo "Importing local assets"
"./$engine" --headless --path tps-demo --rendering-method gl_compatibility --import >import.log 2>&1
echo "Ready in $dest"
