# Examples

Ready-to-use configurations for `finish-reason-proxy`.

## OpenCode

- `opencode-generic.json` — any OpenAI-compatible upstream.
- `opencode-cloudru.json` — Cloud.ru Foundation Models + GigaChat 4.

Copy the relevant file to `opencode.json` in your project root and adjust
`model` / `models` to match your provider.

## curl

`curl-stream.sh` sends a streaming chat completion through the proxy and
prints the last few SSE lines. Use it to verify that `finish_reason` is
injected:

```bash
export API_KEY="your-key"
chmod +x curl-stream.sh
./curl-stream.sh