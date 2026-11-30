#!/usr/bin/env bash
set -euo pipefail
if [[ "$(uname -s)" != Darwin ]]; then
  echo 'This installer is for macOS. Windows: use install.ps1; Linux: use pipx.' >&2
  exit 1
fi
repo='DOVEPCDIABLE/wc-light'
tag="${1:-latest}"
if [[ "$tag" == latest ]]; then
  tag=$(curl -fsSL --proto '=https' "https://api.github.com/repos/$repo/releases/latest" | /usr/bin/plutil -extract tag_name raw -o - -)
fi
if [[ ! "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+([.-][A-Za-z0-9.-]+)?$ ]]; then
  echo 'Invalid release version.' >&2; exit 1
fi
arch=$(uname -m)
asset="web-copy-lite-${tag#v}-macos-$arch.tar.gz"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
base="https://github.com/$repo/releases/download/$tag"
curl -fsSL --proto '=https' "$base/$asset" -o "$tmp/$asset"
curl -fsSL --proto '=https' "$base/SHA256SUMS.txt" -o "$tmp/SHA256SUMS.txt"
expected=$(awk -v target="$asset" '$2 == target { print $1 }' "$tmp/SHA256SUMS.txt")
if [[ ! "$expected" =~ ^[0-9a-fA-F]{64}$ ]]; then
  echo 'Release checksum missing or invalid.' >&2; exit 1
fi
printf '%s  %s\n' "$expected" "$tmp/$asset" | shasum -a 256 -c -
tar -xzf "$tmp/$asset" -C "$tmp" webcopy
bindir="${WCL_INSTALL_DIR:-$HOME/.local/bin}"
mkdir -p "$bindir"
install -m 755 "$tmp/webcopy" "$bindir/webcopy"
echo "Installed $bindir/webcopy"
echo "Add $bindir to PATH if needed, then run: webcopy --serve"
