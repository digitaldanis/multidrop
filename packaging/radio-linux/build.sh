#!/bin/bash
# MultiDrop's AirDrop radio for Linux, as the package multidrop-radio: the
# system service that lends the Wi-Fi card to MultiDrop while AirDrop is on.
#
# It is owlyd by T4T5 (https://github.com/t4t5/owly, MIT), built here from its
# source at a fixed commit, so that nobody has to install it separately. It
# keeps its name on the D-Bus and takes the place of a separate `owly` package.
#
#   packaging/radio-linux/build.sh deb [OUTDIR]     Debian, Ubuntu (needs dpkg-dev)
#   packaging/radio-linux/build.sh rpm [OUTDIR]     Fedora (needs rpm-build)
#   packaging/radio-linux/build.sh install          any other: build and install (asks for sudo)
#   packaging/radio-linux/build.sh uninstall
#
# Needs Rust 1.88 or newer. Without MultiDrop's package manager entry
# ("install") updating means running it again.
set -euo pipefail
umask 022

REV=9d4b0fe23ba0625922eb500115093a0d738da749        # v0.5.0
OWLY=0.5.0
SOURCE=https://github.com/t4t5/owly.git
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
VERSION=$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT/pyproject.toml")
WHAT=${1:-}
case $WHAT in
  deb|rpm|install|uninstall) ;;
  *) sed -n '2,/^set /p' "$0" | grep '^#' | cut -c3-; exit 2 ;;
esac
OUT=$(realpath -m "${2:-$ROOT/dist}")
SRC=$ROOT/build/owly

if [ ! -d "$SRC/.git" ]; then
  git init -q "$SRC"
fi
if [ "$(git -C "$SRC" rev-parse -q --verify HEAD || true)" != $REV ]; then
  git -C "$SRC" fetch -q --depth 1 "$SOURCE" $REV
  git -C "$SRC" -c advice.detachedHead=false checkout -q -f $REV
fi
INSTALL=$SRC/packaging/install.sh

# With SELinux the service must live in /usr/libexec (see owly's install.sh).
unset DESTDIR PREFIX BINDIR LIBDIR LIBEXECDIR DATADIR HOOKDIR HELPERDIR
if [ "$WHAT" = rpm ] || { [ "$WHAT" != deb ] && [ -d /sys/fs/selinux ]; }; then
  export LIBEXECDIR=/usr/libexec
fi
export LICENSEDIR=/usr/share/doc/multidrop-radio DOCDIR=/usr/share/doc/multidrop-radio
export TARGET=$SRC/target

if [ "$WHAT" = uninstall ]; then
  sudo systemctl stop owlyd.service 2>/dev/null || true
  "$INSTALL" --list owly | xargs -d '\n' sudo rm -f --
  sudo systemctl daemon-reload
  echo removed
  exit 0
fi

(cd "$SRC" && CARGO_TARGET_DIR=$TARGET cargo build --release --locked -p owlyd -p owly-cli)

if [ "$WHAT" = install ]; then
  if command -v owly >/dev/null && ! [ -e /usr/share/doc/multidrop-radio/LICENSE ]; then
    echo "owly is installed already ($(command -v owly)); MultiDrop uses that one" >&2
    exit 1
  fi
  sudo env LICENSEDIR=$LICENSEDIR DOCDIR=$DOCDIR TARGET="$TARGET" \
    ${LIBEXECDIR:+LIBEXECDIR=$LIBEXECDIR} "$INSTALL" owly
  sudo systemctl daemon-reload
  sudo nmcli general reload conf 2>/dev/null || true
  echo "installed; turn AirDrop on in MultiDrop"
  exit 0
fi

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
STAGE=$WORK/root
DESTDIR=$STAGE "$INSTALL" owly
strip --strip-unneeded "$STAGE${LIBEXECDIR:-/usr/lib}/owly/owlyd" "$STAGE/usr/bin/owly"
mkdir -p "$OUT"
SUMMARY="AirDrop's Wi-Fi radio for MultiDrop"

# After installing: NetworkManager has to leave the radio's interfaces alone.
# A service that is not in use restarts, so that an update takes effect.
cat > "$WORK/after" <<'SH'
if [ -d /run/systemd/system ]; then
  systemctl daemon-reload || true
  if systemctl is-active --quiet NetworkManager; then
    nmcli general reload conf >/dev/null 2>&1 || true
  fi
  if [ "$(busctl --auto-start=no get-property io.github.t4t5.Owly /io/github/t4t5/Owly \
      io.github.t4t5.Owly.Radio1 State 2>/dev/null)" = 's "idle"' ]; then
    systemctl try-restart owlyd.service || true
  fi
fi
SH

if [ "$WHAT" = deb ]; then
  ARCH=$(dpkg --print-architecture)
  mkdir "$WORK/debian" "$STAGE/DEBIAN"
  printf 'Source: multidrop-radio\n\nPackage: multidrop-radio\nArchitecture: any\n' > "$WORK/debian/control"
  LIBS=$(cd "$WORK" && dpkg-shlibdeps -O "$STAGE/usr/lib/owly/owlyd" "$STAGE/usr/bin/owly" \
         | sed -n 's/^shlibs:Depends=//p')
  [ -n "$LIBS" ] || { echo "dpkg-shlibdeps found no libraries" >&2; exit 1; }
  { echo '#!/bin/sh'; echo 'set -e'; echo '[ "$1" = configure ] || exit 0'; cat "$WORK/after"; } \
    > "$STAGE/DEBIAN/postinst"
  # Wi-Fi comes back before the service goes.
  printf '#!/bin/sh\nset -e\n[ "$1" = remove ] || exit 0\nsystemctl stop owlyd.service 2>/dev/null || true\n' \
    > "$STAGE/DEBIAN/prerm"
  printf '#!/bin/sh\nset -e\n[ "$1" = remove ] && [ -d /run/systemd/system ] || exit 0\nsystemctl daemon-reload || true\n' \
    > "$STAGE/DEBIAN/postrm"
  chmod 755 "$STAGE"/DEBIAN/p*
  mv "$STAGE/usr/share/doc/multidrop-radio/LICENSE" "$STAGE/usr/share/doc/multidrop-radio/copyright"
  cat > "$STAGE/DEBIAN/control" <<EOF
Package: multidrop-radio
Version: $VERSION
Architecture: $ARCH
Maintainer: digitaldanis <336468140+digitaldanis@users.noreply.github.com>
Installed-Size: $(du -sk --exclude=DEBIAN "$STAGE" | cut -f1)
Section: net
Priority: optional
Homepage: https://github.com/digitaldanis/multidrop
Depends: $LIBS, dbus, systemd, polkitd | policykit-1, network-manager, iproute2, iputils-ping, mount
Recommends: hostapd
Provides: owly (= $OWLY)
Conflicts: owly
Replaces: owly
Description: $SUMMARY
 AirDrop talks over Apple's own Wi-Fi link, AWDL. This system service speaks it
 on about 25 Wi-Fi cards from Intel, MediaTek and Realtek and lends the card to
 MultiDrop while AirDrop is on. Built from owlyd $OWLY by T4T5 (MIT).
EOF
  PACKAGE=$OUT/multidrop-radio_${VERSION}_$ARCH.deb
  dpkg-deb --root-owner-group -Zxz --build "$STAGE" "$PACKAGE" >/dev/null
else
  ARCH=$(uname -m)
  {
    echo '%dir /usr/libexec/owly'
    echo '%dir /usr/share/doc/multidrop-radio'
    "$INSTALL" --list owly
  } > "$WORK/files"
  cat > "$WORK/radio.spec" <<EOF
Name: multidrop-radio
Version: $VERSION
Release: 1
Summary: $SUMMARY
License: MIT
URL: https://github.com/digitaldanis/multidrop
Requires: dbus systemd polkit NetworkManager iproute iputils util-linux-core
Recommends: hostapd
Provides: owly = $OWLY
Conflicts: owly
Obsoletes: owly <= $OWLY
%global debug_package %{nil}
%global source_date_epoch_from_changelog 0
%description
AirDrop talks over Apple's own Wi-Fi link, AWDL. This system service speaks it
on about 25 Wi-Fi cards from Intel, MediaTek and Realtek and lends the card to
MultiDrop while AirDrop is on. Built from owlyd $OWLY by T4T5 (MIT).
%install
cp -a $STAGE/. %{buildroot}/
%files -f $WORK/files
%post
$(cat "$WORK/after")
%preun
if [ "\$1" -eq 0 ]; then systemctl stop owlyd.service 2>/dev/null || :; fi
EOF
  rpmbuild -bb --quiet --define "_topdir $WORK/rpmbuild" "$WORK/radio.spec"
  PACKAGE=$OUT/multidrop-radio-$VERSION-1.$ARCH.rpm
  cp "$WORK/rpmbuild/RPMS/$ARCH/multidrop-radio-$VERSION-1.$ARCH.rpm" "$PACKAGE"
fi
echo "$PACKAGE"
