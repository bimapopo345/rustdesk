#!/bin/bash
# Local side of the secret handoff: handoff.sh <run id>
# For each OS job, waits for its pubkey artifact, encrypts the peer secret (env.sh secret on the
# peer host) to it and commits it as e2e/mcp/secret-<run>-<os>.b64 through the contents API.
set -euo pipefail
RUN=$1; R=rustdesk/rustdesk; B=e2e/mcp-stdio
K=${KEYDIR:?set KEYDIR}/handoff-$RUN; mkdir -p "$K"; chmod 700 "$K"
ssh "${PEER_HOST:?set PEER_HOST}" 'bash ~/rd-mcp-e2e/env.sh secret' > "$K/secret"
test "$(wc -l < "$K/secret")" -eq 4 && ! grep -qx '' "$K/secret"
left="windows linux macos"
for i in $(seq 1080); do
  for os in $left; do
    rm -rf "$K/$os"
    gh run download "$RUN" -R $R -n "pubkey-$os" -D "$K/$os" > /dev/null 2>&1 || continue
    test -s "$K/$os/pub.pem" || continue
    openssl pkeyutl -encrypt -pubin -inkey "$K/$os/pub.pem" -in "$K/secret" -pkeyopt rsa_padding_mode:oaep \
      -pkeyopt rsa_oaep_md:sha256 -pkeyopt rsa_mgf1_md:sha256 | openssl base64 -A > "$K/$os.b64"
    test -s "$K/$os.b64"
    gh api -X PUT "repos/$R/contents/e2e/mcp/secret-$RUN-$os.b64" -f message="e2e: peer secret for run $RUN $os" \
      -f branch=$B -f content="$(openssl base64 -A < "$K/$os.b64")" --jq .commit.sha
    echo "$(date +%T) pushed $os"
    left=$(echo $left | tr ' ' '\n' | grep -vx "$os" | tr '\n' ' ' || true)
  done
  [ -z "${left// /}" ] && break
  sleep 10
done
rm -f "$K/secret"
[ -z "${left// /}" ] || { echo "no pubkey from: $left"; exit 1; }
