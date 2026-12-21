#!/bin/bash
# AirDrop on Linux: install Owly (https://github.com/t4t5/owly, MIT), the
# system service that speaks Apple's AWDL on many Wi-Fi cards. MultiDrop turns
# it on and off by itself afterwards, without a password.
# Downloads the official package, checks its SHA-256 and installs it.
set -euo pipefail

VERSION=0.5.0
DEB_SHA=88563c6b3cfe20e3e62c1866a32fd976ccfee1fa3596f4463322b254ae369ea8
RPM_SHA=819b78a5e1695839503d731c7820f89b9ce0b038183e72485f721cab5a89fbc2
BASE=https://github.com/t4t5/owly/releases/download/v$VERSION

have() { command -v "$1" >/dev/null; }

if have owly; then
  echo "Owly is installed already: $(owly --version)"
elif [ "$(uname -m)" != x86_64 ]; then
  echo "Owly has packages for x86_64 only; see https://github.com/t4t5/owly#install" >&2
  exit 1
elif have pacman; then
  echo "Arch: install the AUR package, e.g.: yay -S owly" >&2
  exit 1
else
  if have apt-get; then
    file=owly_$VERSION-1_amd64.deb sha=$DEB_SHA install=(apt-get install -y)
  elif have dnf; then
    file=owly-$VERSION-1.x86_64.rpm sha=$RPM_SHA install=(dnf install -y)
  else
    echo "No package for this distribution; see https://github.com/t4t5/owly#install" >&2
    exit 1
  fi
  dir=$(mktemp -d)
  trap 'rm -rf "$dir"' EXIT
  chmod 755 "$dir"        # apt reads the file as its own user
  curl -fsSL --retry 3 -o "$dir/$file" "$BASE/$file"
  echo "$sha  $dir/$file" | sha256sum -c --quiet -
  sudo "${install[@]}" "$dir/$file"
fi

echo
owly doctor || true
echo
echo "Turn AirDrop on in MultiDrop now. If your card is listed as untested above, see"
echo "https://github.com/t4t5/owly#supported-hardware for how to try it anyway."
