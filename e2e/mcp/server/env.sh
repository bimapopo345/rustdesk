#!/bin/bash
# The MCP stdio e2e peer side on a Linux host: rustdesk-server 1.1.16 on the host (31115-31119) and one
# peer container running the official 1.5.5 --server. env.sh up | id | secret | down
set -euo pipefail
D=$HOME/rd-mcp-e2e; cd $D
IP=$(ip -4 -o addr show scope global | awk '{print $4}' | cut -d/ -f1 | head -1)
srv() { (cd $D/run/srv && exec setsid nohup "${@:2}") >> $D/logs/$1.log 2>&1 < /dev/null & }
case $1 in
up)
  mkdir -p dl run/srv run/peer logs
  [ -f dl/oss.zip ] || curl -sSfL -o dl/oss.zip https://github.com/rustdesk/rustdesk-server/releases/download/1.1.16/rustdesk-server-linux-amd64.zip
  echo "0565c41affe6c3f409b0bddfaf5a24ccbf3f64f5f8e3fec250b69a0d5f6bdbcf  dl/oss.zip" | sha256sum -c -
  [ -f dl/rustdesk-1.5.5-x86_64.deb ] || curl -sSfL -o dl/rustdesk-1.5.5-x86_64.deb https://github.com/rustdesk/rustdesk/releases/download/1.5.5/rustdesk-1.5.5-x86_64.deb
  echo "351ad84e10042e061170287ef5332c9fd8d2c8a41596441ea1fefbc452f4f26f  dl/rustdesk-1.5.5-x86_64.deb" | sha256sum -c -
  python3 -c "import zipfile; zipfile.ZipFile('dl/oss.zip').extractall('dl/oss')"
  chmod +x dl/oss/amd64/hbbs dl/oss/amd64/hbbr
  srv hbbs $D/dl/oss/amd64/hbbs -p 31116 -r $IP:31117
  srv hbbr $D/dl/oss/amd64/hbbr -p 31117
  sleep 3
  [ -s run/pw ] || python3 -c "import secrets; print(secrets.token_urlsafe(12))" > run/pw
  [ -s run/salt ] || python3 -c "import secrets; print(secrets.token_hex(4))" > run/salt
  nice -n 19 podman build -q -t rdmcp-peer -f Containerfile.peer . > logs/build.log 2>&1
  podman rm -f -t 0 rdmcp-peer > /dev/null 2>&1 || true
  podman run -d --name rdmcp-peer --userns=keep-id --shm-size=512m -e HOME=/work/run/peer -e DISPLAY=:99 \
    -v $D:/work rdmcp-peer sleep infinity > /dev/null
  podman exec rdmcp-peer sh /work/peer-init.sh "$IP" "$(cat run/srv/id_ed25519.pub)" "$(cat run/pw)" "$(cat run/salt)"
  ss -lntu | grep -cE ":3111[5-9] " ;;
id)
  podman exec rdmcp-peer rustdesk --get-id 2>/dev/null | tail -1 | tr -d '\r\n ' ;;
secret)
  # ip, key, peer id, the saved-password hash sha256(password + salt)
  printf '%s\n%s\n%s\n%s\n' "$IP" "$(cat run/srv/id_ed25519.pub)" "$(bash $D/env.sh id)" \
    "$(printf '%s%s' "$(cat run/pw)" "$(cat run/salt)" | sha256sum | cut -d' ' -f1)" ;;
down)
  podman rm -f -t 0 rdmcp-peer > /dev/null 2>&1 || true
  podman rmi -f rdmcp-peer > /dev/null 2>&1 || true
  for p in $(pgrep -u "$(id -u)" -x "hbbs|hbbr" || true); do
    case $(readlink /proc/$p/cwd) in $D/run/srv) kill $p;; esac
  done ;;
esac
