#!/bin/sh
# Builds Jarvis.app. Usage: build.sh [where/Jarvis.app]
set -e
cd "$(dirname "$0")"
APP="${1:-$HOME/Applications/Jarvis.app}"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cat > "$APP/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>app.jarvis.assistant</string>
<key>CFBundleName</key><string>Jarvis</string>
<key>CFBundleExecutable</key><string>Jarvis</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>1.0</string>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>LSUIElement</key><true/>
<key>NSMicrophoneUsageDescription</key><string>Jarvis listens for its name and your requests. Your voice stays on this Mac.</string>
<key>NSAppleEventsUsageDescription</key><string>Jarvis controls apps when you ask it to.</string>
<key>NSCalendarsFullAccessUsageDescription</key><string>Jarvis reads and adds events when you ask it to.</string>
<key>NSContactsUsageDescription</key><string>Jarvis looks up people when you ask it to message or email them.</string>
</dict></plist>
EOF
swiftc -O -suppress-warnings -o "$APP/Contents/MacOS/Jarvis" ./*.swift
codesign --force --sign - "$APP" 2>/dev/null
echo "Built $APP"
