#!/bin/bash
# The repository and its logs are public, so the server address, its keys and the password reach
# a runner encrypted to a key it made.
#   secret.sh keygen <dir>          make <dir>/priv.pem and <dir>/pub.pem
#   secret.sh wait <dir> <name>     wait for secret-<run>-<name>.b64 on the branch, decrypt to <dir>/secret.txt
#   secret.sh seal <in-dir> <out>   tar <in-dir> and encrypt it to me.pub.pem: screenshots show a peer's ID
set -euo pipefail
OPENSSL=openssl
[ -x /opt/homebrew/opt/openssl@3/bin/openssl ] && OPENSSL=/opt/homebrew/opt/openssl@3/bin/openssl
HERE=$(cd "$(dirname "$0")" && pwd)
OAEP=(-pkeyopt rsa_padding_mode:oaep -pkeyopt rsa_oaep_md:sha256 -pkeyopt rsa_mgf1_md:sha256)
case $1 in
keygen)
  mkdir -p "$2"
  $OPENSSL genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$2/priv.pem" 2>/dev/null
  $OPENSSL pkey -in "$2/priv.pem" -pubout -out "$2/pub.pem"
  ;;
wait)
  d=$2
  path="e2e/udp-seal-tick/secret-${GITHUB_RUN_ID}-$3.b64"
  for _ in $(seq 1080); do
    if gh api "repos/$GITHUB_REPOSITORY/contents/$path?ref=$GITHUB_REF_NAME" --jq .content \
        > "$d/content.b64" 2>/dev/null && test -s "$d/content.b64"; then
      break
    fi
    sleep 10
  done
  test -s "$d/content.b64"
  $OPENSSL base64 -d -in "$d/content.b64" -out "$d/secret.b64"
  $OPENSSL base64 -d -A -in "$d/secret.b64" -out "$d/secret.bin"
  $OPENSSL pkeyutl -decrypt -inkey "$d/priv.pem" "${OAEP[@]}" -in "$d/secret.bin" -out "$d/secret.txt"
  test "$(wc -l < "$d/secret.txt" | tr -d ' ')" -ge 3
  ;;
seal)
  in=$2; out=$3
  mkdir -p "$in" "$out"
  tar -czf "$out/r.tgz" -C "$in" .
  $OPENSSL rand -hex 32 | tr -d '\r\n' > "$out/k"
  $OPENSSL enc -aes-256-cbc -pbkdf2 -salt -pass stdin -in "$out/r.tgz" -out "$out/shots.tgz.enc" < "$out/k"
  $OPENSSL pkeyutl -encrypt -pubin -inkey "$HERE/me.pub.pem" "${OAEP[@]}" -in "$out/k" -out "$out/key.enc"
  rm -f "$out/k" "$out/r.tgz"
  ;;
*)
  echo "usage: $0 keygen|wait|seal ..." >&2
  exit 2
  ;;
esac
