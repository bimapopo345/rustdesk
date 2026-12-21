#!/usr/bin/env bash
set -euo pipefail
peer="$RUNNER_TEMP/peer/usr/share/rustdesk"
export XDG_SESSION_TYPE=x11
sudo systemd-run --quiet --unit=folder-test-desktop --uid="$(id -un)" --property=PAMName=login \
  --setenv="DISPLAY=$DISPLAY" --setenv="XAUTHORITY=$XAUTHORITY" --setenv=XDG_SESSION_TYPE=x11 \
  /usr/bin/xterm -title "File transfer test" -e /usr/bin/sleep 3000
sleep 2
loginctl list-sessions --no-legend | awk 'END { print "Desktop sessions", NR }'
export TRANSFER_LIB="$peer/lib/librustdesk.so"
export TRANSFER_PASSWORD="$(openssl rand -hex 16)"
echo "::add-mask::$TRANSFER_PASSWORD"
fx="$RUNNER_TEMP/fx"
export REPRO_ROOT="$fx" REPRO_HOME="$HOME"
start=$(date +%s)
python3 -I ../repro-mktree.py "$fx/a/big" "$REPRO_LEAVES"
echo "built $REPRO_LEAVES hidden leaves in $(( $(date +%s) - start ))s"
mkdir -p "$fx/a/small/empty" && echo small > "$fx/a/small/file.txt"
for d in b bv c; do
  mkdir -p "$fx/$d/proj"
  for i in $(seq -w 1 20); do echo "file $i" > "$fx/$d/proj/f$i.txt"; done
done
mkfifo "$fx/b/proj/.fifo" "$fx/bv/proj/fifo"
python3 -I -c 'import socket, sys; socket.socket(socket.AF_UNIX).bind(sys.argv[1])' "$fx/c/proj/.sock"
ls -la "$fx/b/proj" "$fx/c/proj" | grep -v ' f[0-9]'
echo "home: $(find "$HOME" -xdev -type d 2>/dev/null | wc -l) dirs, $(find "$HOME" -xdev -type d -path '*/.*' 2>/dev/null | wc -l) under hidden names"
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
echo 'Ubuntu 24.04 | Official 1.5.5 Linux peer | Direct loopback' > "$RUNNER_TEMP/counts"
for target in master pr; do
  case $target in
    master) revision=e71a2b0b3; export REPRO_SCENARIOS=timeout,socket,fifo-visible,fifo ;;
    pr) revision=8219927ea; export REPRO_SCENARIOS=timeout,socket,fifo ;;
  esac
  stop_peer
  HOME="$RUNNER_TEMP/controlled" XDG_CONFIG_HOME="$RUNNER_TEMP/controlled/.config" "$peer/rustdesk" --server > "$RUNNER_TEMP/peer-$target.log" 2>&1 &
  server=$!
  for n in {1..30}; do ss -lnt 'sport = :21118' | grep -q LISTEN && break; sleep 1; done
  ss -lnt 'sport = :21118' | grep -q LISTEN || { echo 'The local peer did not start'; exit 1; }
  git show "$revision:flutter/lib/models/file_model.dart" > lib/models/file_model.dart
  export XDG_CONFIG_HOME="$RUNNER_TEMP/$target-config"
  mkdir -p "$XDG_CONFIG_HOME/rustdesk"
  printf '[options]\ncustom-rendezvous-server = "127.0.0.1"\n' > "$XDG_CONFIG_HOME/rustdesk/RustDesk2.toml"
  echo "$target $revision" | tee -a "$RUNNER_TEMP/counts"
  TRANSFER_BUILD=$target flutter test --no-pub -r expanded --timeout 720s test/repro_17757_test.dart 2>&1 | tee "$RUNNER_TEMP/$target.log" || true
  grep '^RESULT ' "$RUNNER_TEMP/$target.log" >> "$RUNNER_TEMP/counts" || true
done
cat "$RUNNER_TEMP/counts"
