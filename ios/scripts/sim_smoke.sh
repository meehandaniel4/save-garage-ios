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
  sleep 1
done
if [ -z "$ok" ]; then   # the engine may be up with its output elsewhere: look for its listening socket
  LPORT=$(lsof -nP -a -c PocketGar -iTCP@127.0.0.1 -sTCP:LISTEN 2>/dev/null | awk 'NR>1{sub(/.*:/,"",$9); print $9; exit}')
  [ -n "$LPORT" ] && echo "::warning::engine.log has no start line, but PocketGarage listens on $LPORT (answers $(curl -s -o /dev/null -w '%{http_code}' -m 5 http://127.0.0.1:$LPORT/api/state))"
fi
echo "----- engine.log -----"; cat "$LOG" 2>/dev/null || echo "(no log at $LOG)"; echo "----------------------"
xcrun simctl io "$DEV" screenshot "$OUT/1-launch.png" >/dev/null 2>&1 || true
# one annotation per text block: GitHub shows a step's annotations on the run page, newlines encoded as %0A
note() {  # note <level> <title> <file>
  [ -s "$3" ] || return 0
  printf '::%s title=%s::%s\n' "$1" "$2" "$(tail -c 6000 "$3" | sed -e 's/%/%25/g' -e 's/\r//g' | awk 'BEGIN{ORS="%0A"} {print}')"
}
if [ -z "$ok" ]; then
  echo "::error::The engine did not start in the Simulator"
  tail -60 "$LOG" > /tmp/pg-engine-tail.txt 2>/dev/null || echo "(no log at $LOG)" > /tmp/pg-engine-tail.txt
  note error "engine.log (last lines)" /tmp/pg-engine-tail.txt
  ls -la "$DATA/Documents" "$DATA/Documents/Logs" > /tmp/pg-docs.txt 2>&1
  lsof -nP -iTCP -sTCP:LISTEN 2>/dev/null | grep -i -E "pocketga|^COMMAND" >> /tmp/pg-docs.txt
  note warning "app Documents and listening ports" /tmp/pg-docs.txt
  xcrun simctl spawn "$DEV" log show --last 3m --predicate 'process == "PocketGarage" AND NOT subsystem BEGINSWITH "com.apple"' --style compact 2>/dev/null \
    | grep -v -E "com.apple.WebKit|com.apple.network|CFNetwork|RunningBoard" | tail -60 > /tmp/pg-syslog.txt
  cat /tmp/pg-syslog.txt
  note error "system log, PocketGarage (not WebKit)" /tmp/pg-syslog.txt
  exit 1
fi
PORT=$(grep -o "Save Garage running: http://127.0.0.1:[0-9]*" "$LOG" | tail -1 | sed 's/.*://')
CODE=$(curl -s -o /dev/null -w '%{http_code}' -m 5 "http://127.0.0.1:$PORT/api/state")
SERVER=$(curl -s -D - -o /dev/null -m 5 "http://127.0.0.1:$PORT/api/state" | grep -i '^server:' | tr -d '\r')
echo "engine on port $PORT answers $CODE without the session token ($SERVER)"
[ "$CODE" = 403 ] || { echo "::error::expected 403 without the token, got $CODE"; exit 1; }
# the page can take a while to draw on a CI Simulator: screenshots at three points, then what the page reported
PLOG="$DATA/Documents/Logs/page.log"
sleep 15;  xcrun simctl io "$DEV" screenshot "$OUT/2-home-15s.png"
sleep 30;  xcrun simctl io "$DEV" screenshot "$OUT/3-home-45s.png"
sleep 45;  xcrun simctl io "$DEV" screenshot "$OUT/4-home-90s.png"
echo "----- page.log -----"; cat "$PLOG" 2>/dev/null || echo "(no page log at $PLOG)"; echo "--------------------"
if [ -s "$PLOG" ]; then cp "$PLOG" /tmp/pg-page.txt; else echo "(no page log at $PLOG)" > /tmp/pg-page.txt; fi
note notice "page.log (what the page reported)" /tmp/pg-page.txt
tail -40 "$LOG" | grep -v -i token > /tmp/pg-engine-tail.txt
note notice "engine.log (last lines)" /tmp/pg-engine-tail.txt
xcrun simctl spawn "$DEV" log show --last 2m --predicate 'process == "PocketGarage"' --style compact 2>/dev/null | grep -i -E "pocketgarage|error|fault" | tail -30 || true
# More screens: launch again with the screenshot tour (-PGTour 1, EngineWebView.swift and ios-shell.js). It scrolls to the
# Xbox card, opens Open a save, shows the Xbox path's first step, Find a feature, Credits and the footer; it presses
# nothing that sends, uploads, signs in or deletes. Each stop is a line in page.log ("tour stop N name"); one screenshot
# per stop, a few seconds after it. A tour that doesn't run is a warning, not a failed smoke test.
EVERY=6
xcrun simctl terminate "$DEV" "$BUNDLE" >/dev/null 2>&1 || true
sleep 2
xcrun simctl launch "$DEV" "$BUNDLE" -PGTour 1 -PGTourEvery "$EVERY"
# The tour is stepped from here: after each screenshot this script creates Logs/tour-next and the app takes the next
# stop (EngineWebView.swift watches for the file), so a slow screenshot never falls behind the page.
NEXT="$(dirname "$PLOG")/tour-next"
n=1; waited=0; shots=0
while [ "$waited" -lt 240 ]; do
  line=$(grep -o "tour stop $n [a-z0-9-]*" "$PLOG" 2>/dev/null | tail -1)
  if [ -n "$line" ]; then
    name=${line##* }
    sleep 3   # let the page draw this stop
    xcrun simctl io "$DEV" screenshot "$OUT/5-tour-$(printf '%02d' "$n")-$name.png" >/dev/null 2>&1 && shots=$((shots + 1))
    n=$((n + 1)); waited=0
    touch "$NEXT"
    continue
  fi
  grep -q "tour done" "$PLOG" 2>/dev/null && break
  sleep 1; waited=$((waited + 1))
done
rm -f "$NEXT"
grep "tour " "$PLOG" 2>/dev/null | sed 's/^/page.log: /'
if [ "$shots" -eq 0 ]; then
  echo "::warning::The screenshot tour didn't run (no 'tour stop' line in page.log)"
else
  echo "screenshot tour: $shots screens"
  grep -q "(not found)" "$PLOG" 2>/dev/null && echo "::warning::Some tour stops found nothing to show: $(grep -o 'tour stop [0-9]* [a-z0-9-]* (not found)' "$PLOG" | tr '\n' ';')"
fi
echo "Smoke test passed on $DEV"
