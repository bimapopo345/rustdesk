#!/bin/bash
# The servers the runners reach, straight on the host so that hbbs sees each peer's own address:
#   OSS = rustdesk-server 1.1.16 on 42116/42117, which has no seal; NEW = the PR's hbbs/hbbr on
#   41116/41117, which seals. Both run under one key pair, so a device moves from OSS to NEW as it
#   would across a server upgrade.
# pub-tick.sh up | down | peers <image tag> | ctl
D=/home/ubuntu/rd-verify-tc; . $D/us-lib.sh
IP=$(ip -4 -o addr show ens16 | awk '{print $4}' | cut -d/ -f1)
srv() { mkdir -p $D/run/$1; (cd $D/run/$1 && exec setsid nohup "${@:3}") >> $L/$2.log 2>&1 < /dev/null & }
mine() { for p in $(pgrep -u $(id -u) -x "$1"); do case $(readlink /proc/$p/cwd) in $2) echo $p;; esac; done; }
case $1 in
up)
  rm -rf $D/run/pub-oss $D/run/pub-new; mkdir -p $D/run/pub-oss $D/run/pub-new
  srv pub-oss pub-hbbs-oss $D/dl/oss/amd64/hbbs -p 42116 -r $IP:42117
  for _ in $(seq 40); do [ -s $D/run/pub-oss/id_ed25519.pub ] && break; sleep 0.5; done
  cp $D/run/pub-oss/id_ed25519 $D/run/pub-oss/id_ed25519.pub $D/run/pub-new/
  srv pub-oss pub-hbbr-oss $D/dl/oss/amd64/hbbr -p 42117
  srv pub-new pub-hbbs-new $D/bin/hbbs-new -p 41116 -r $IP:41117
  srv pub-new pub-hbbr-new $D/bin/hbbr-new -p 41117
  sleep 4; echo "udp listeners: $(ss -lnu | grep -cE ":4[12]116 ")"
  cmp -s $D/run/pub-oss/id_ed25519.pub $D/run/pub-new/id_ed25519.pub && echo "one key on both";;
down)
  for p in $(mine "hbbs.*|hbbr.*|hbbs|hbbr" "$D/run/pub-*"); do kill $p; done
  for p in $(mine python3 $D); do grep -qa ctl-tick.py /proc/$p/cmdline && kill $p; done; true;;
peers)
  # lxn registers with NEW, lxs with OSS. Each is a host and a controller.
  T=${2:?image tag}
  pp() { n=$1; $P ps -aq --filter "name=^$n\$" | xargs -r $P rm -f -t 0 >/dev/null 2>&1; rm -rf $D/run/$n; mkdir -p $D/run/$n
    $P run -d --name $n --userns=keep-id --shm-size=512m -e HOME=/work/run/$n -e DISPLAY=:99 -v $D:/work rdseal-peer-$T sleep infinity >/dev/null
    $P exec $n sh /work/us-peer-init.sh $n $IP:$2 "$(key pub-oss)" "$PW" $IP:$3; }
  pp lxn 41116 41117; pp lxs 42116 42117
  sleep 30; for n in lxn lxs; do echo "$n id chars: $(peer_id $n | wc -c)"; done;;
ctl)
  (cd $D && exec setsid nohup python3 $D/ctl-tick.py) >> $L/ctl.log 2>&1 < /dev/null & sleep 1; echo "control channel: $(ss -lnt | grep -c ":41120 ")";;
esac
