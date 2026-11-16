#!/bin/sh
set -eu
: "${MODEL:?Set MODEL to the local Ollama model you want to download}"
ollama serve &
server_pid=$!
trap 'kill "$server_pid" 2>/dev/null || true' EXIT INT TERM
until ollama list >/dev/null 2>&1; do
    kill -0 "$server_pid"
    sleep 1
done
ollama pull "$MODEL"
