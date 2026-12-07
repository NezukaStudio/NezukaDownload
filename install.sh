#!/data/data/com.termux/files/usr/bin/bash
set -e

[ "$(uname -m)" = "aarch64" ] || { echo "Only aarch64 is supported"; exit 1; }

pkg install -y ffmpeg
curl -fL "https://github.com/NezukaStudio/NezukaDownload/releases/latest/download/dwn-aarch64" -o "$PREFIX/bin/dwn"
chmod +x "$PREFIX/bin/dwn"
echo "Done! Try: dwn --help"