#!/bin/sh
# Inside the peer container as uid 1000. $1 server ip, $2 key, $3 password, $4 salt
S=$1; K=$2; PW=$3; SALT=$4; C=$HOME/.config/rustdesk
mkdir -p $C
printf "password = '%s'\nsalt = '%s'\n" "$PW" "$SALT" > $C/RustDesk.toml
printf "rendezvous_server = ''\nnat_type = 0\nserial = 0\n\n[options]\ncustom-rendezvous-server = '%s:31116'\nrelay-server = '%s:31117'\nkey = '%s'\nenable-lan-discovery = 'N'\n" $S $S "$K" > $C/RustDesk2.toml
(Xvfb :99 -screen 0 1280x800x24 -nolisten tcp > /dev/null 2>&1 &)
sleep 1
(openbox > /dev/null 2>&1 &)
(python3 /work/typed.py /work/logs/typed.log > /work/logs/typed.out 2>&1 &)
(rustdesk --server > /work/logs/peer.server.out 2>&1 &)
sleep 1
