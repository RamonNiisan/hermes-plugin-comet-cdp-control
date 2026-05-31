#!/usr/bin/env bash
set -euo pipefail
for host in 127.0.0.1 localhost; do
  echo "--- $host ---"
  curl -fsS "http://$host:9222/json/version" | python3 -m json.tool || true
done
