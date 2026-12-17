#!/bin/bash
# Pocket Garage CI smoke test: install the Simulator build on the newest iPhone Pro simulator, launch it, check that the
# embedded Python started the Save Garage engine (its log line, and its server answering), and take screenshots.
set -uo pipefail
APP="${1:?usage: sim_smoke.sh <PocketGarage.app> <screens folder>}"
OUT="${2:?usage: sim_smoke.sh <PocketGarage.app> <screens folder>}"
BUNDLE=io.github.meehandaniel4.pocketgarage
mkdir -p "$OUT"

DEV=$(xcrun simctl list devices available -j | python3 -c '
import json, re, sys
d = json.load(sys.stdin)["devices"]
best = None
for rt, devs in d.items():
    if "iOS" not in rt: continue
    v = tuple(int(x) for x in re.findall(r"\d+", rt.split("iOS")[-1]))
    for dev in devs:
        m = re.fullmatch(r"iPhone (\d+) Pro", dev["name"])
        if m:
            key = (int(m.group(1)), v)
            if best is None or key > best[0]: best = (key, dev["udid"], dev["name"], rt)
print(best[1] if best else "")
print(best[2] + " / " + best[3] if best else "", file=sys.stderr)
')
[ -n "$DEV" ] || { echo "no iPhone Pro simulator found"; xcrun simctl list devices available; exit 1; }
xcrun simctl boot "$DEV" 2>/dev/null || true
xcrun simctl bootstatus "$DEV" -b
xcrun simctl status_bar "$DEV" override --time 9:41 --batteryState charged --batteryLevel 100 2>/dev/null || true
xcrun simctl install "$DEV" "$APP"
xcrun simctl launch "$DEV" "$BUNDLE"

DATA=$(xcrun simctl get_app_container "$DEV" "$BUNDLE" data)
LOG="$DATA/Documents/Logs/engine.log"
ok=""
for i in $(seq 1 120); do
  if [ -f "$LOG" ] && grep -q "Save Garage running: http://127.0.0.1:" "$LOG"; then ok=1; break; fi
  if [ -f "$LOG" ] && grep -q "Traceback" "$LOG" && [ "$i" -gt 20 ]; then break; fi
  sleep 1
done
echo "----- engine.log -----"; cat "$LOG" 2>/dev/null || echo "(no log at $LOG)"; echo "----------------------"
xcrun simctl io "$DEV" screenshot "$OUT/1-launch.png" >/dev/null 2>&1 || true
if [ -z "$ok" ]; then
  echo "::error::The engine did not start in the Simulator"
  xcrun simctl spawn "$DEV" log show --last 3m --predicate 'process == "PocketGarage"' --style compact 2>/dev/null | tail -80
  exit 1
fi
PORT=$(grep -o "Save Garage running: http://127.0.0.1:[0-9]*" "$LOG" | tail -1 | sed 's/.*://')
CODE=$(curl -s -o /dev/null -w '%{http_code}' -m 5 "http://127.0.0.1:$PORT/api/state")
SERVER=$(curl -s -D - -o /dev/null -m 5 "http://127.0.0.1:$PORT/api/state" | grep -i '^server:' | tr -d '\r')
echo "engine on port $PORT answers $CODE without the session token ($SERVER)"
[ "$CODE" = 403 ] || { echo "::error::expected 403 without the token, got $CODE"; exit 1; }
sleep 10
xcrun simctl io "$DEV" screenshot "$OUT/2-home-portrait.png"
xcrun simctl spawn "$DEV" log show --last 2m --predicate 'process == "PocketGarage"' --style compact 2>/dev/null | grep -i -E "pocketgarage|error|fault" | tail -30 || true
echo "Smoke test passed on $DEV"
