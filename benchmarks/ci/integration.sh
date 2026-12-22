#!/bin/bash
set -euo pipefail
runtime="$(mktemp -d)"
curl -fsSL --retry 3 https://github.com/ollama/ollama/releases/download/v0.40.25/ollama-linux-amd64.tar.zst -o "$runtime/pkg.zst"
echo "48dae470e2cf4a5d42d36dcf8a9364facef4bd277bf2a7a5e7518a9991d4ef99  $runtime/pkg.zst" | sha256sum -c -
tar --zstd -xf "$runtime/pkg.zst" -C "$runtime" --exclude='*/cuda*' --exclude='*/vulkan*'
export PATH="$runtime/bin:$PATH"
# The job runner owns this loopback service and stops it with the ephemeral VM.
ollama serve </dev/null >"$runtime/server.log" 2>&1 &
curl --retry 6 --retry-connrefused -fsS "$OLLAMA_HOST/api/version"
for i in 1 2 3; do
    if ollama pull qwen3:14b >"$runtime/pull.log" 2>&1; then break; fi
    tail -c 300 "$runtime/pull.log"
    sleep 5
done
curl -fsS "$OLLAMA_HOST/api/tags" | tee results/models.json
python -c "import json; assert any(m['digest']=='bdbd181c33f2ed1b31c972991882db3cf4d192569092138a7d29e973cd9debe8' for m in json.load(open('results/models.json'))['models'])"
curl -fsS "$OLLAMA_HOST/api/generate" -d '{"model":"qwen3:14b","keep_alive":"30m","options":{"num_ctx":8192}}'
