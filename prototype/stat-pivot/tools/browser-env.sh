#!/bin/sh
# Sets up a private copy of the shared libraries headless Chromium needs (no root, nothing installed system-wide), and
# prints the two environment variables to export before running a Playwright script. Used for looking at the UI.
#   eval "$(sh tools/browser-env.sh)"
set -e
LIBS=${BROWSER_LIBS:-/tmp/browser-libs}
if [ ! -d "$LIBS/usr/lib" ]; then
  mkdir -p "$LIBS" /tmp/apt/state/lists/partial /tmp/apt/cache/archives/partial /tmp/debs
  OPTS="-o Dir::State=/tmp/apt/state -o Dir::Cache=/tmp/apt/cache -o Dir::State::status=/var/lib/dpkg/status -o Debug::NoLocking=1 -o APT::Sandbox::User="
  (cd /tmp/debs && apt-get $OPTS update >/dev/null 2>&1 || true
   for p in libnspr4 libnss3 libatk1.0-0t64 libatk-bridge2.0-0t64 libcups2t64 libxkbcommon0 libgbm1 libasound2t64 \
            libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libdrm2 libpango-1.0-0 libatspi2.0-0t64 libxi6 libxtst6 \
            libx11-6 libxext6 libxcb1 libxrender1 libxau6 libxdmcp6 libx11-xcb1 libxcb-shm0 libcairo2 libexpat1 \
            libglib2.0-0t64 libdbus-1-3 libudev1 libwayland-server0 libffi8 libpcre2-8-0 libbsd0 libmd0 libfontconfig1 \
            libfreetype6 libpng16-16t64 libpixman-1-0 libxcb-render0 libharfbuzz0b libfribidi0 libthai0 libdatrie1 \
            libgraphite2-3 libbrotli1 libxres1 libavahi-client3 libavahi-common3 libgnutls30t64 libp11-kit0 libidn2-0 \
            libunistring5 libtasn1-6 libnettle8t64 libhogweed6t64 libgmp10 libgssapi-krb5-2 libkrb5-3 libk5crypto3 \
            libkrb5support0 libkeyutils1 libcom-err2 libwayland-client0 fonts-dejavu-core; do
     apt-get $OPTS download "$p" >/dev/null 2>&1 || true
   done
   for d in *.deb; do dpkg-deb -x "$d" "$LIBS"; done)
fi
mkdir -p /tmp/fc
cat > /tmp/fc/fonts.conf <<EOF
<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig><dir>$LIBS/usr/share/fonts</dir><cachedir>/tmp/fc/cache</cachedir></fontconfig>
EOF
echo "export LD_LIBRARY_PATH=$LIBS/usr/lib/aarch64-linux-gnu:$LIBS/usr/lib/x86_64-linux-gnu:$LIBS/lib/aarch64-linux-gnu:$LIBS/lib/x86_64-linux-gnu"
echo "export FONTCONFIG_FILE=/tmp/fc/fonts.conf"
