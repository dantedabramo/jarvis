#!/bin/bash
# Builds dist/Jarvis.dmg, with everything inside the app. Needs uv and Xcode's command line tools.
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/dist"; APP="$OUT/mac/Jarvis.app"; RES="$APP/Contents/Resources"
rm -rf "$OUT/mac" "$OUT/Jarvis.dmg"; mkdir -p "$OUT/mac"
sh "$ROOT/app/build.sh" "$APP"
[ -z "$1" ] || /usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $1" "$APP/Contents/Info.plist"
# A complete Python of its own, so people need nothing else installed
uv python install 3.13 --install-dir "$OUT/uvpython" --no-bin
for d in "$OUT"/uvpython/cpython-3.13*; do [ -L "$d" ] || cp -R "$d" "$RES/python"; done
PY="$RES/python/bin/python3.13"
rm -f "$RES"/python/lib/python3.13/EXTERNALLY-MANAGED
uv pip install -q --python "$PY" --break-system-packages -r "$ROOT/requirements.txt"
cp -R "$ROOT/core" "$RES/core"; cp "$ROOT/LICENSE" "$RES/"
cd "$RES/python"
find bin -type f ! -name python3.13 -delete; find bin -type l -delete  # helper scripts nobody needs
rm -rf include share lib/tcl* lib/tk* lib/itcl* lib/thread* lib/pkgconfig lib/python3.13/test lib/python3.13/idlelib lib/python3.13/tkinter lib/python3.13/ensurepip lib/python3.13/config-*
find "$RES" -name __pycache__ -type d -prune -exec rm -rf {} +
# Compiled ahead of time: nothing may be written inside a signed app
"$PY" -B -m compileall -qq -f -j 0 --invalidation-mode unchecked-hash lib/python3.13 "$RES/core" || true
find "$RES" -type f \( -name '*.so' -o -name '*.dylib' -o -perm -u+x \) -print0 | while IFS= read -r -d '' f; do
  case "$(file -b "$f")" in *Mach-O*) codesign --force --sign - "$f" 2>/dev/null ;; esac
done
codesign --force --sign - "$APP"
codesign --verify --strict "$APP"
ln -s /Applications "$OUT/mac/Applications"
for try in 1 2 3 4 5; do  # sometimes the disk is briefly busy
  hdiutil create -quiet -volname Jarvis -srcfolder "$OUT/mac" -format ULMO -ov "$OUT/Jarvis.dmg" && break
  [ $try -lt 5 ] && sleep 5
done
ls -lh "$OUT/Jarvis.dmg"
