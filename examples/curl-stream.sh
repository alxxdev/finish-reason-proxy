#!/usr/bin/env bash
# Verify that the proxy injects finish_reason into the SSE stream.
# Usage: API_KEY=... ./curl-stream.sh

set -euo pipefail

: "${API_KEY:?API_KEY is required}"

curl -sN -X POST "http://127.0.0.1:8787/v1/chat/completions" \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "your-model",
    "max_tokens": 200,
    "stream": true,
    "messages": [
      { "role": "user", "content": "Say hello in one word." }
    ]
  }' | tail -5