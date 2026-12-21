#!/usr/bin/env bash
# Throwaway #17757 e2e on Linux. The host runs `rustdesk --server` as the runner user (it reads
# files in the connection itself, no CM): the PR CI deb or the official 1.5.5 deb. The Flutter
# controller of the PR runs in flutter test with either deb's librustdesk.so. Run from flutter/.
set -euo pipefail
export XDG_SESSION_TYPE=x11
sudo systemd-run --quiet --unit=folder-test-desktop --uid="$(id -un)" --property=PAMName=login \
  --setenv="DISPLAY=$DISPLAY" --setenv="XAUTHORITY=$XAUTHORITY" --setenv=XDG_SESSION_TYPE=x11 \
  /usr/bin/xterm -title "File transfer test" -e /usr/bin/sleep 3000
sleep 2
loginctl list-sessions --no-legend | awk 'END { print "Desktop sessions", NR }'
export TRANSFER_PASSWORD="$(openssl rand -hex 16)"
echo "::add-mask::$TRANSFER_PASSWORD"
fx="$RUNNER_TEMP/fx"
export REPRO_ROOT="$fx"
start=$(date +%s)
python3 -I ../repro-mktree.py "$fx/a/big" "$REPRO_LEAVES"
echo "built $REPRO_LEAVES hidden leaves in $(( $(date +%s) - start ))s"
mkdir -p "$fx/a/small/empty" && echo small > "$fx/a/small/file.txt"
for d in b c e u; do
  mkdir -p "$fx/$d/proj"
  for i in $(seq -w 1 20); do echo "file $i" > "$fx/$d/proj/f$i.txt"; done
done
mkfifo "$fx/b/proj/.fifo"
python3 -I -c 'import socket, sys; socket.socket(socket.AF_UNIX).bind(sys.argv[1])' "$fx/c/proj/.sock"
for d in e u; do echo secret > "$fx/$d/proj/.secret"; chmod 000 "$fx/$d/proj/.secret"; done
cat "$fx/e/proj/.secret" 2>/dev/null && { echo 'the runner user can still read a mode-000 file'; exit 1; }
ls -la "$fx/b/proj" "$fx/c/proj" "$fx/e/proj" "$fx/u/proj" | grep -v ' f[0-9]'
cfg="$RUNNER_TEMP/controlled/.config/rustdesk"
mkdir -p "$cfg"
printf 'password = "%s"\n' "$TRANSFER_PASSWORD" > "$cfg/RustDesk.toml"
cat > "$cfg/RustDesk2.toml" <<'END'
[options]
direct-server = 'Y'
whitelist = '127.0.0.1/32,::ffff:127.0.0.1/128'
custom-rendezvous-server = '127.0.0.1'
verification-method = 'use-permanent-password'
END
server=
stop_peer() { [[ -n $server ]] && kill -9 "$server" 2>/dev/null || true; server=; sleep 1; }
trap stop_peer EXIT
echo "Ubuntu 24.04 | host: rustdesk --server as the runner user | direct loopback | PR $PR_SHA" > "$RUNNER_TEMP/counts"
phase() { # name host lib scenarios
  local name=$1 host="$RUNNER_TEMP/$2/usr/share/rustdesk" lib="$RUNNER_TEMP/$3/usr/share/rustdesk/lib/librustdesk.so"
  stop_peer
  HOME="$RUNNER_TEMP/controlled" XDG_CONFIG_HOME="$RUNNER_TEMP/controlled/.config" "$host/rustdesk" --server > "$RUNNER_TEMP/peer-$name.log" 2>&1 &
  server=$!
  for n in {1..30}; do ss -lnt 'sport = :21118' | grep -q LISTEN && break; sleep 1; done
  ss -lnt 'sport = :21118' | grep -q LISTEN || { echo 'The local peer did not start'; exit 1; }
  export XDG_CONFIG_HOME="$RUNNER_TEMP/$name-config" TRANSFER_LIB="$lib" TRANSFER_BUILD="$name" REPRO_SCENARIOS="$4"
  mkdir -p "$XDG_CONFIG_HOME/rustdesk"
  printf '[options]\ncustom-rendezvous-server = "127.0.0.1"\n' > "$XDG_CONFIG_HOME/rustdesk/RustDesk2.toml"
  echo "$name (host $(sha256sum "$host/lib/librustdesk.so" | cut -c1-16), lib $(sha256sum "$lib" | cut -c1-16))" | tee -a "$RUNNER_TEMP/counts"
  flutter test --no-pub -r expanded --timeout 720s test/repro_17757_test.dart 2>&1 | tee "$RUNNER_TEMP/$name.log" || true
  grep -E '^RESULT |^Connected to ' "$RUNNER_TEMP/$name.log" >> "$RUNNER_TEMP/counts" || true
}
phase hostpr-ctlpr peerpr peerpr timeout,socket,fifo,unreadable,upload-unreadable
phase host155-ctlpr peer155 peerpr unreadable,upload-unreadable
phase hostpr-ctl155 peerpr peer155 unreadable
cat "$RUNNER_TEMP/counts"
