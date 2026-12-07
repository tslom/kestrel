#!/bin/bash
# Build a double-clickable "Kestrel.app" for this machine.
#
# The bundle is machine-specific (absolute paths baked in) and gitignored —
# regenerate it any time with:  ./scripts/make-app.sh
# It launches the pywebview desktop launcher (backend/launch_app.py) with no
# Terminal window, and shows up as its own Dock icon while running.
#
# You do NOT need to re-run this after changing frontend code: the launcher
# rebuilds frontend/dist itself when sources are newer. Re-run it when the
# repo moves, when node/claude move to a different prefix, or after a
# `brew upgrade python@3.12` (see the interpreter copy below).
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP="$REPO/Kestrel.app"
# The bundle's name before the rename. Left behind, it keeps a second
# registration in LaunchServices and a stale icon in Spotlight.
OLD_APP="$REPO/Vault Dashboard.app"
MACOS="$APP/Contents/MacOS"
RES="$APP/Contents/Resources"
VENV="$REPO/backend/.venv"
LOG=/tmp/vault-dashboard-app.log

# A Finder launch inherits none of your shell PATH — it gets
# /usr/gnu/bin:/usr/local/bin:/bin:/usr/bin and nothing else. Both tools the
# app shells out to live outside that: npm (the launcher's frontend rebuild)
# and claude (every console session). Resolve them now and bake in their dirs,
# which is the same posture as the absolute repo path below.
need_dirs=()
for tool in npm node claude; do
  if p="$(command -v "$tool" 2>/dev/null)"; then
    need_dirs+=("$(dirname "$p")")
  else
    echo "WARNING: '$tool' not found on PATH — the app will be missing it." >&2
  fi
done
# de-dupe, preserving order
EXTRA_PATH="$(printf '%s\n' "${need_dirs[@]}" | awk '!seen[$0]++' | paste -sd: -)"
echo "Baking PATH prefix: $EXTRA_PATH"

# Which interpreter binary the app runs as decides who macOS thinks it is.
# CoreFoundation resolves the venv's python symlink to the real framework
# binary and walks *up* from there, landing in Python.framework's own
# Python.app — so the menu bar said "Python", the Dock showed the generic
# rocket, and the bundle id was org.python.python no matter what our
# Info.plist claimed. Copying the framework's tiny launcher stub into this
# bundle puts the running executable *inside* us, and the identity is ours.
STUB_SRC="$("$VENV/bin/python" -c 'import sys, os; print(os.path.join(sys.base_prefix, "Resources/Python.app/Contents/MacOS/Python"))')"

echo "Building frontend (npm run build)…"
npm --prefix "$REPO/frontend" run build

echo "Assembling $APP …"
if [ -d "$OLD_APP" ]; then
  /System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister \
    -u "$OLD_APP" 2>/dev/null || true
  rm -rf "$OLD_APP"
  echo "Removed the old $OLD_APP"
fi
rm -rf "$APP"
mkdir -p "$MACOS" "$RES"
cp "$REPO/scripts/dashboard.icns" "$RES/icon.icns"

if [ -x "$STUB_SRC" ]; then
  cp "$STUB_SRC" "$MACOS/Kestrel"
  chmod +x "$MACOS/Kestrel"
  echo "Bundled interpreter: $STUB_SRC"
else
  # Non-framework build (pyenv without --enable-framework, say). The app still
  # works; it just shows up as Python. The run script falls back on its own.
  echo "WARNING: no framework stub at $STUB_SRC — the app will be named" >&2
  echo "         'Python' in the menu bar and Dock." >&2
fi

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Kestrel</string>
  <key>CFBundleDisplayName</key><string>Kestrel</string>
  <!-- Kept from before the rename to Kestrel: the id is what the microphone
       grant and Launch Services know this app by. -->
  <key>CFBundleIdentifier</key><string>local.vault-dashboard</string>
  <key>CFBundleVersion</key><string>1.0</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>run</string>
  <key>CFBundleIconFile</key><string>icon</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <!-- Voice console. Without this key macOS refuses the microphone outright
       (and for a direct AVFoundation request would kill the process); the
       string is what the system permission dialog shows, once, per app. -->
  <key>NSMicrophoneUsageDescription</key><string>Talk to the console instead of typing. Audio is transcribed on this Mac and never leaves it.</string>
  <!-- The "control Contacts / Messages / Reminders" prompt's text; without it macOS may refuse silently. -->
  <key>NSAppleEventsUsageDescription</key><string>Kestrel sends the texts you approve, adds contacts you ask for, and rings alarms through Reminders.</string>
  <!-- Local Network Privacy: the prompt's text, and the Bonjour types it may
       browse (TV remote control, AirPlay). See the LC_UUID step below. -->
  <key>NSLocalNetworkUsageDescription</key><string>Kestrel uses the local network to find and control devices like your TV.</string>
  <key>NSBonjourServices</key>
  <array>
    <string>_samsungmsf._tcp</string>
    <string>_airplay._tcp</string>
  </array>
</dict>
</plist>
PLIST

cat > "$MACOS/run" <<RUN
#!/bin/bash
# Generated by scripts/make-app.sh — do not edit; regenerate instead.
# Redirect everything from here down, so the fallback notice below is logged
# too. -u on the interpreter: block-buffered stdout through this redirect
# means a crash flushes nothing and the log reads empty exactly when you need
# it. Owner-only: request lines carry person keys (numbers, emails).
touch "$LOG" && chmod 600 "$LOG"
exec >> "$LOG" 2>&1
echo "=== launch \$(date '+%Y-%m-%d %H:%M:%S') ==="

export PATH="$EXTRA_PATH:\$PATH"
# The CLI subscription login is shadowed by an API key, and a Finder launch
# can still pick one up from a shell profile a wrapper sourced. Belt and
# braces: the console must use the subscription.
unset ANTHROPIC_API_KEY
cd "$REPO/backend"

HERE="\$(cd "\$(dirname "\$0")" && pwd)"
STUB="\$HERE/Kestrel"

# Run the bundled interpreter with the venv's packages rather than the venv's
# python: sys.executable has to stay inside this bundle for the app to keep
# its own name and icon. Globbed, so a python minor bump doesn't need an edit.
SITE=(\$(echo "$VENV"/lib/python*/site-packages))

# The stub is linked against an exact Cellar path, so \`brew upgrade python\`
# leaves a copy that can't load. Probe it — launching as "Python" beats not
# launching, and the log says how to fix it.
if [ -x "\$STUB" ] && [ -d "\${SITE[0]:-}" ] && "\$STUB" -c "" 2>/dev/null; then
  export PYTHONPATH="\${SITE[0]}"
  exec "\$STUB" -u launch_app.py
fi

echo "[app] bundled interpreter unusable — falling back to the venv."
echo "[app] the window will be named 'Python'; re-run scripts/make-app.sh to fix."
source .venv/bin/activate
exec python -u launch_app.py
RUN
chmod +x "$MACOS/run"

# Signed with a stable local identity (DESIGN.md → Setup, "Signing"). Notification
# Center refuses an unsigned bundle, and the stub must be re-signed as ours. Ad hoc
# pinned every privacy grant to one build's cdhash, so each rebuild voided them;
# a self-signed certificate makes the requirement "identifier + certificate".
# >>> signing (backend/tests/test_launcher.py runs this block against a fake security/codesign)
SIGN_NAME="Kestrel Local Signing"
LOGIN_KC="${KESTREL_LOGIN_KC:-$HOME/Library/Keychains/login.keychain-db}"
SIGN_PIN="${KESTREL_SIGN_PIN:-$REPO/backend/data/signing-identity}"
# Every matching identity, untrusted included (self-signed is expected): the login keychain by
# path, since a malformed search list once hid every identity the script imported, plus the list.
sign_hashes() {
  { security find-identity -p codesigning "$LOGIN_KC" 2>/dev/null
    security find-identity -p codesigning 2>/dev/null; } |
    awk -v n="\"$SIGN_NAME\"" '/Valid identities only/ {skip=1} /Matching identities/ {skip=0}
                               !skip && index($0, n) && $1 ~ /^[0-9]+\)$/ {print $2}' | sort -u
}
# One identity for every build, or the requirement changes: the pinned hash while it exists,
# else the lowest, pinned from then on.
sign_hash() {
  local all pin
  all="$(sign_hashes)"
  [ -n "$all" ] || return 0
  pin=""
  if [ -f "$SIGN_PIN" ]; then pin="$(tr -d '[:space:]' < "$SIGN_PIN")"; fi
  if [ -z "$pin" ] || ! printf '%s\n' "$all" | grep -qx "$pin"; then
    pin="$(printf '%s\n' "$all" | head -1)"
    mkdir -p "$(dirname "$SIGN_PIN")" && echo "$pin" > "$SIGN_PIN"
  fi
  echo "$pin"
}
keychain_advice() {
  local list
  list="$(security list-keychains -d user 2>/dev/null || true)"
  echo "  keychain search list:" >&2
  printf '%s\n' "$list" | sed 's/^/    /' >&2
  if printf '%s\n' "$list" | grep -q '\.keychain-db [^"]'; then
    echo "  It's malformed: two keychains are joined into one entry. Fix it with:" >&2
    echo "    security list-keychains -d user -s $(printf '%s\n' "$list" | tr -d '"' | tr -s ' \t' '\n' | grep . | sed 's/.*/"&"/' | paste -sd' ' -)" >&2
  elif ! printf '%s\n' "$list" | grep -q "login.keychain-db"; then
    echo "  The login keychain isn't on it. Add it with:" >&2
    echo "    security list-keychains -d user -s \"$LOGIN_KC\" $(printf '%s\n' "$list" | xargs echo)" >&2
  fi
  if ! ( : > "$(dirname "$LOGIN_KC")/.kestrel-probe" ) 2>/dev/null; then
    echo "  This shell can't write your keychains (a sandbox?). Run ./scripts/make-app.sh in Terminal.app." >&2
  fi
  rm -f "$(dirname "$LOGIN_KC")/.kestrel-probe"
}
if [ -z "$(sign_hash)" ]; then
  echo "Creating the signing identity \"$SIGN_NAME\" in your login keychain (once)…"
  tmp="$(mktemp -d)"
  cat > "$tmp/cert.cnf" <<CNF
[req]
distinguished_name = dn
x509_extensions = ext
prompt = no
[dn]
CN = $SIGN_NAME
[ext]
basicConstraints = critical,CA:false
keyUsage = critical,digitalSignature
extendedKeyUsage = critical,codeSigning
CNF
  /usr/bin/openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -config "$tmp/cert.cnf" \
    -keyout "$tmp/key.pem" -out "$tmp/cert.pem" 2>/dev/null
  /usr/bin/openssl pkcs12 -export -inkey "$tmp/key.pem" -in "$tmp/cert.pem" -out "$tmp/id.p12" \
    -passout pass:kestrel -name "$SIGN_NAME" 2>/dev/null
  if ! import_err="$(security import "$tmp/id.p12" -k "$LOGIN_KC" -P kestrel -T /usr/bin/codesign 2>&1 >/dev/null)"; then
    echo "WARNING: security import failed: $import_err" >&2
  fi
  rm -rf "$tmp"
fi
SIGN="$(sign_hash)"
if [ -z "$SIGN" ]; then
  echo "WARNING: no \"$SIGN_NAME\" identity in $LOGIN_KC — signing ad hoc; privacy grants won't survive the next rebuild." >&2
  if [ -n "${import_err:-}" ]; then echo "  security import said: $import_err" >&2; fi
  keychain_advice
  SIGN=-
  KC_ARG=""
else
  echo "Signing as \"$SIGN_NAME\" ($SIGN)."
  KC_ARG="--keychain=$LOGIN_KC"
fi
# Ad hoc takes no keychain; bash 3.2 (macOS) can't expand an empty array under set -u.
sign_code() {
  if [ -n "$KC_ARG" ]; then codesign --force "$KC_ARG" --sign "$SIGN" "$@"
  else codesign --force --sign "$SIGN" "$@"; fi
}
# <<< signing

# Local Network Privacy names a process by its executable's Mach-O UUID, and a
# byte copy of the stub shares Python.app's, so LAN access was judged (and
# silently denied) as org.python.python. A UUID of our own makes it Kestrel's.
if [ -x "$MACOS/Kestrel" ]; then
  "$VENV/bin/python" "$REPO/scripts/set_macho_uuid.py" "$MACOS/Kestrel" local.vault-dashboard
  sign_code --identifier local.vault-dashboard "$MACOS/Kestrel"
fi
sign_code "$APP"
echo "Signed: $(codesign -d -r- "$APP" 2>&1 | tail -1)"

# LaunchServices caches the old identity (it saw this path as org.python.python
# on every previous launch). Without this the Dock keeps the rocket icon until
# a logout.
touch "$APP"
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister \
  -f "$APP" 2>/dev/null || true

echo "Done. Launch it from Finder ($APP) or drag it to your Dock."
