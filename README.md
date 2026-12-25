# finish-reason-proxy

Local proxy that injects `finish_reason` into OpenAI-compatible SSE streams.

Fixes clients that fail with `Stream ended without finish_reason` when the
upstream provider returns a streaming response without a terminal
`finish_reason`.

## Problem

Some OpenAI-compatible providers return SSE streams where no chunk contains
`finish_reason`. Clients like OpenCode, Codex CLI, Pi and Cursor treat this
as an incomplete stream and either fail or retry forever.

This proxy sits between the client and the upstream provider, watches the
SSE stream, and injects a terminal chunk with `"finish_reason": "stop"`
before `[DONE]` if none was seen.

## Scope

- Works with `POST /v1/chat/completions` and `stream: true`.
- Other endpoints are proxied unchanged.
- Provider-agnostic: any OpenAI-compatible upstream that omits `finish_reason`
  can benefit.

## Requirements

- Python 3.8+
- No external dependencies (standard library only)

## Usage

```bash
python3 proxy.py --upstream https://your-provider.example/v1 --host 127.0.0.1 --port 8788
```

Or via environment variables:

```bash
export API_KEY="your-key"
export UPSTREAM_BASE_URL="https://your-provider.example/v1"
python3 proxy.py
```

Flags override `UPSTREAM_BASE_URL`, `LISTEN_HOST` and `LISTEN_PORT`.
Defaults: host `127.0.0.1`, port `8788`.

## Tests

```bash
python3 -m unittest discover -s tests -p test_proxy.py
```
