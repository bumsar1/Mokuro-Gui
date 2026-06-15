#!/bin/zsh
# Build Mokuro.app — a drag & drop front-end for the `mokuro` CLI.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
APP="$DIR/Mokuro.app"
RES="$APP/Contents/Resources"
MACOS="$APP/Contents/MacOS"

# python.org framework build — PyTorch (a mokuro dep) has wheels for it.
PYTHON="/Library/Frameworks/Python.framework/Versions/3.13/bin/python3"
[ -x "$PYTHON" ] || PYTHON="$(command -v python3)"

echo "→ Using Python: $PYTHON"
echo "→ Cleaning old build..."
rm -rf "$APP"
mkdir -p "$RES" "$MACOS"

echo "→ Copying resources..."
cp "$DIR/mokuro_app.py" "$RES/"
[ -f "$DIR/logo.png" ] || "$PYTHON" "$DIR/make_logo.py"
cp "$DIR/logo.png" "$RES/"

echo "→ Building icon..."
ICONSET="$DIR/AppIcon.iconset"
rm -rf "$ICONSET"; mkdir -p "$ICONSET"
for SIZE in 16 32 64 128 256 512; do
    sips -s format png -z $SIZE $SIZE "$DIR/logo.png" \
         --out "$ICONSET/icon_${SIZE}x${SIZE}.png" >/dev/null
    sips -s format png -z $((SIZE*2)) $((SIZE*2)) "$DIR/logo.png" \
         --out "$ICONSET/icon_${SIZE}x${SIZE}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$RES/AppIcon.icns"
rm -rf "$ICONSET"

echo "→ Writing launcher..."
cat > "$MACOS/Mokuro" <<EOF
#!/bin/zsh
export PATH="/opt/homebrew/bin:/usr/local/bin:\$PATH"
RES="\$(cd "\$(dirname "\$0")/../Resources" && pwd)"
# Force arm64 on Apple-Silicon hardware: the universal2 framework Python must
# not run as x86_64, or the arm64-built numpy/torch fail to load. Check the
# HARDWARE (hw.optional.arm64 == 1 even under Rosetta), not the running arch —
# uname -m would report x86_64 when launched in a Rosetta context. Explicit
# if/else avoids zsh's no-word-split behaviour on "\$ARCH". The Python also
# self-re-execs arm64 as a second safety net.
if [ "\$(/usr/sbin/sysctl -n hw.optional.arm64 2>/dev/null)" = "1" ]; then
    exec /usr/bin/arch -arm64 "$PYTHON" "\$RES/mokuro_app.py" "\$@"
else
    exec "$PYTHON" "\$RES/mokuro_app.py" "\$@"
fi
EOF
chmod +x "$MACOS/Mokuro"

echo "→ Writing Info.plist..."
cat > "$APP/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
    "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key>          <string>Mokuro</string>
    <key>CFBundleDisplayName</key>   <string>Mokuro</string>
    <key>CFBundleIdentifier</key>    <string>dk.cadesign.mokuro</string>
    <key>CFBundleVersion</key>       <string>1.0</string>
    <key>CFBundlePackageType</key>   <string>APPL</string>
    <key>CFBundleExecutable</key>    <string>Mokuro</string>
    <key>CFBundleIconFile</key>      <string>AppIcon</string>
    <key>LSMinimumSystemVersion</key><string>12.0</string>
    <key>NSHighResolutionCapable</key><true/>
    <key>LSUIElement</key>           <false/>
    <key>CFBundleDocumentTypes</key>
    <array>
      <dict>
        <key>CFBundleTypeName</key>  <string>Manga folder or archive</string>
        <key>CFBundleTypeRole</key>  <string>Viewer</string>
        <key>LSItemContentTypes</key>
        <array>
          <string>public.folder</string>
          <string>public.zip-archive</string>
        </array>
      </dict>
    </array>
</dict>
</plist>
EOF

echo "→ Clearing quarantine flag..."
xattr -cr "$APP"

echo ""
echo "✓ Built: $APP"
echo "  Double-click to run, or drag it to /Applications."
echo "  First launch installs mokuro (one time)."
