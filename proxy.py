#!/usr/bin/env python3
"""Local proxy: inject finish_reason into OpenAI-compatible SSE streams.

Workaround for clients that fail when upstream omits finish_reason
(e.g. "OpenAI Chat stream ended without finish_reason").
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

UPSTREAM_BASE_URL = (os.environ.get("UPSTREAM_BASE_URL") or "").rstrip("/")

LISTEN_HOST = os.environ.get("LISTEN_HOST", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("LISTEN_PORT", "8788"))

HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
}


def _upstream_conn():
    u = urlsplit(UPSTREAM_BASE_URL)
    if u.scheme == "https":
        return http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=300)
    return http.client.HTTPConnection(u.hostname, u.port or 80, timeout=300)


def _upstream_path(path: str) -> str:
    base_path = urlsplit(UPSTREAM_BASE_URL).path.rstrip("/")
    if base_path and (path == base_path or path.startswith(base_path + "/")):
        return path
    return base_path + path


def _choice_indexes(payload: dict) -> tuple[set[int], set[int]]:
    seen: set[int] = set()
    finished: set[int] = set()
    choices = payload.get("choices")
    if not isinstance(choices, list):
        return seen, finished
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        idx = choice.get("index", 0)
        if not isinstance(idx, int):
            idx = 0
        seen.add(idx)
        if choice.get("finish_reason") is not None:
            finished.add(idx)
    return seen, finished


def _inject_chunk(last_payload: dict | None, missing_indexes: set[int]) -> bytes:
    indexes = sorted(missing_indexes) or [0]
    chunk = {
        "id": "chatcmpl-proxy-finish",
        "object": "chat.completion.chunk",
        "choices": [{"index": idx, "delta": {}, "finish_reason": "stop"} for idx in indexes],
    }
    if isinstance(last_payload, dict):
        for key in ("id", "object", "created", "model"):
            value = last_payload.get(key)
            if value is not None:
                chunk[key] = value
    return f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode("utf-8")


def process_sse_lines(lines, write, log=lambda _msg: None) -> dict[str, object]:
    saw_chat_data = False
    saw_done = False
    injected = False
    pending_lines: list[str] = []
    pending_data_lines: list[str] = []
    seen_indexes: set[int] = set()
    finished_indexes: set[int] = set()
    last_payload: dict | None = None

    def inject_if_needed() -> None:
        nonlocal injected
        if injected or not saw_chat_data:
            return
        missing = seen_indexes - finished_indexes
        if seen_indexes and not missing:
            return
        if not seen_indexes:
            missing = {0}
        write(_inject_chunk(last_payload, missing))
        injected = True
        log(f"finish-reason-proxy: injected finish_reason for indexes {sorted(missing)}")

    def flush_event() -> bool:
        nonlocal saw_chat_data, saw_done, pending_lines, pending_data_lines, last_payload
        if not pending_lines:
            return False

        for line in pending_data_lines:
            if line.strip() == "[DONE]":
                saw_done = True
                continue
            try:
                payload = json.loads(line)
            except Exception:
                continue
            if not isinstance(payload, dict):
                continue
            seen, finished = _choice_indexes(payload)
            if seen or "choices" in payload:
                saw_chat_data = True
                last_payload = payload
                seen_indexes.update(seen)
                finished_indexes.update(finished)

        if saw_done:
            inject_if_needed()
            for line in pending_lines:
                write((line + "\n").encode("utf-8"))
            write(b"\n")
            pending_lines = []
            pending_data_lines = []
            return True

        for line in pending_lines:
            write((line + "\n").encode("utf-8"))
        write(b"\n")
        pending_lines = []
        pending_data_lines = []
        return False

    for line_bytes in lines:
        line = line_bytes.decode("utf-8", errors="replace").rstrip("\r\n")
        if line == "":
            if flush_event():
                return {
                    "saw_chat_data": saw_chat_data,
                    "saw_done": saw_done,
                    "injected": injected,
                    "seen_indexes": sorted(seen_indexes),
                }
            continue

        pending_lines.append(line)
        if line.startswith(":"):
            continue

        field, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if field == "data":
            pending_data_lines.append(value)

    if pending_lines:
        if flush_event():
            return {
                "saw_chat_data": saw_chat_data,
                "saw_done": saw_done,
                "injected": injected,
                "seen_indexes": sorted(seen_indexes),
            }

    if saw_chat_data and not saw_done:
        inject_if_needed()
        write(b"data: [DONE]\n\n")

    return {
        "saw_chat_data": saw_chat_data,
        "saw_done": saw_done,
        "injected": injected,
        "seen_indexes": sorted(seen_indexes),
    }


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return b""
        return self.rfile.read(length)

    def _forward_headers(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for k, v in self.headers.items():
            if k.lower() in HOP_BY_HOP:
                continue
            out[k] = v
        out["Host"] = urlsplit(UPSTREAM_BASE_URL).netloc
        # Avoid compressed upstream SSE; this proxy parses text lines.
        out["Accept-Encoding"] = "identity"
        return out

    def do_GET(self) -> None:
        self._proxy()

    def do_POST(self) -> None:
        self._proxy()

    def do_PUT(self) -> None:
        self._proxy()

    def do_DELETE(self) -> None:
        self._proxy()

    def do_PATCH(self) -> None:
        self._proxy()

    def _proxy(self) -> None:
        body = self._read_body()
        conn = _upstream_conn()
        try:
            conn.request(
                self.command,
                _upstream_path(self.path),
                body=body,
                headers=self._forward_headers(),
            )
            resp = conn.getresponse()
            content_type = resp.headers.get("Content-Type", "")
            is_sse = "text/event-stream" in content_type.lower()

            self.send_response(resp.status, resp.reason)
            for k, v in resp.getheaders():
                lk = k.lower()
                if lk in HOP_BY_HOP:
                    continue
                if is_sse and lk == "content-length":
                    continue
                self.send_header(k, v)
            self.send_header("Connection", "close")
            if is_sse:
                self.send_header("Cache-Control", "no-cache")
            self.end_headers()

            if not is_sse:
                self.wfile.write(resp.read())
                self.wfile.flush()
                self.close_connection = True
                return

            self._stream_sse(resp)
        except Exception as exc:
            try:
                msg = json.dumps(
                    {"error": {"message": str(exc), "type": "proxy_error"}}
                ).encode("utf-8")
                self.send_response(502, "Bad Gateway")
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(msg)))
                self.end_headers()
                self.wfile.write(msg)
            except Exception:
                pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _stream_sse(self, resp: http.client.HTTPResponse) -> None:
        def write(chunk: bytes) -> None:
            self.wfile.write(chunk)
            self.wfile.flush()

        process_sse_lines(
            iter(resp.readline, b""),
            write,
            log=lambda msg: sys.stderr.write(msg + "\n"),
        )


def _port_number(value: str) -> int:
    try:
        port = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid port: {value!r}")
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError(f"port out of range 1..65535: {port}")
    return port


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Inject finish_reason into OpenAI-compatible SSE streams."
    )
    parser.add_argument(
        "--upstream",
        default=os.environ.get("UPSTREAM_BASE_URL"),
        help="Upstream base URL (or UPSTREAM_BASE_URL).",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("LISTEN_HOST", "127.0.0.1"),
        help="Listen host (or LISTEN_HOST, default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=_port_number,
        default=os.environ.get("LISTEN_PORT", "8788"),
        help="Listen port (or LISTEN_PORT, default: 8788).",
    )
    args = parser.parse_args(argv)
    if not args.upstream:
        parser.error("UPSTREAM_BASE_URL or --upstream is required")
    args.upstream = args.upstream.rstrip("/")
    return args


def main(argv: list[str] | None = None) -> None:
    global UPSTREAM_BASE_URL, LISTEN_HOST, LISTEN_PORT
    args = parse_args(argv)
    UPSTREAM_BASE_URL = args.upstream
    LISTEN_HOST = args.host
    LISTEN_PORT = args.port

    server = ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), Handler)
    print(
        f"finish-reason-proxy listening on http://{LISTEN_HOST}:{LISTEN_PORT} -> {UPSTREAM_BASE_URL}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()