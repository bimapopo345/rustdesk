#!/bin/bash
# results.sh <run id> <dir>: downloads and decrypts results-<os> of a run.
set -euo pipefail
RUN=$1; D=$2; KEY=${KEYDIR:?set KEYDIR}/results.key
for os in windows linux macos; do
  rm -rf "$D/$os.enc"; mkdir -p "$D/$os"
  gh run download "$RUN" -R rustdesk/rustdesk -n "results-$os" -D "$D/$os.enc" > /dev/null 2>&1 || { echo "$os: no results"; continue; }
  kv=$(openssl base64 -d -A < "$D/$os.enc/key.b64" | openssl pkeyutl -decrypt -inkey "$KEY" -pkeyopt rsa_padding_mode:oaep \
    -pkeyopt rsa_oaep_md:sha256 -pkeyopt rsa_mgf1_md:sha256)
  openssl enc -d -aes-256-cbc -K "$(echo "$kv" | sed -n 1p)" -iv "$(echo "$kv" | sed -n 2p)" -in "$D/$os.enc/out.tgz.enc" \
    | tar -C "$D/$os" -xzf -
  echo "$os: $(ls "$D/$os/out" | wc -l) files"
done
