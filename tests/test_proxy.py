import os
import unittest
from unittest.mock import patch

from proxy import parse_args, process_sse_lines


def run(lines):
    out = bytearray()
    logs = []
    res = process_sse_lines(lines, out.extend, log=logs.append)
    return bytes(out), res, logs


class TestSSE(unittest.TestCase):
    def test_injects_before_done(self):
        src = [
            b'data: {"id":"x","object":"chat.completion.chunk","created":1,"model":"m","choices":[{"index":0,"delta":{"content":"hi"},"finish_reason":null}]}\n',
            b"\n",
            b"data: [DONE]\n",
            b"\n",
        ]
        out, res, logs = run(src)
        self.assertTrue(res["injected"])
        self.assertTrue(res["saw_done"])
        self.assertIn(b'"finish_reason": "stop"', out)
        self.assertEqual(out.count(b"data: [DONE]"), 1)
        self.assertLess(out.find(b'"finish_reason": "stop"'), out.find(b"data: [DONE]"))
        self.assertTrue(logs)

    def test_no_inject_when_finish_reason_present(self):
        src = [
            b'data: {"id":"x","object":"chat.completion.chunk","created":1,"model":"m","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n',
            b"\n",
            b"data: [DONE]\n",
            b"\n",
        ]
        out, res, _ = run(src)
        self.assertFalse(res["injected"])
        self.assertEqual(out.count(b'"finish_reason":"stop"'), 1)

    def test_eof_without_done_gets_injected_and_done(self):
        src = [
            b'data: {"id":"x","object":"chat.completion.chunk","created":1,"model":"m","choices":[{"index":0,"delta":{"content":"hi"},"finish_reason":null}]}\n',
            b"\n",
        ]
        out, res, _ = run(src)
        self.assertTrue(res["injected"])
        self.assertFalse(res["saw_done"])
        self.assertTrue(out.endswith(b"data: [DONE]\n\n"))

    def test_done_without_trailing_blank_line_no_double_inject(self):
        src = [
            b'data: {"id":"x","object":"chat.completion.chunk","created":1,"model":"m","choices":[{"index":0,"delta":{"content":"hi"},"finish_reason":null}]}\n',
            b"\n",
            b"data: [DONE]\n",
        ]
        out, res, _ = run(src)
        self.assertTrue(res["injected"])
        self.assertEqual(out.count(b'"finish_reason": "stop"'), 1)
        self.assertEqual(out.count(b"data: [DONE]"), 1)

    def test_preserves_event_field_order(self):
        src = [
            b"event: message\n",
            b"id: 1\n",
            b'data: {"id":"x","object":"chat.completion.chunk","created":1,"model":"m","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n',
            b"\n",
            b"data: [DONE]\n",
            b"\n",
        ]
        out, _, _ = run(src)
        text = out.decode()
        self.assertLess(text.find("event: message"), text.find("id: 1"))
        self.assertLess(text.find("id: 1"), text.find('data: {"id":"x"'))

    def test_multichoice_injects_missing_index_with_metadata(self):
        src = [
            b'data: {"id":"chat42","object":"chat.completion.chunk","created":7,"model":"gpt-x","choices":[{"index":0,"delta":{},"finish_reason":"stop"},{"index":1,"delta":{"content":"x"},"finish_reason":null}]}\n',
            b"\n",
            b"data: [DONE]\n",
            b"\n",
        ]
        out, res, _ = run(src)
        self.assertTrue(res["injected"])
        self.assertIn(b'"id": "chat42"', out)
        self.assertIn(b'"model": "gpt-x"', out)
        self.assertIn(b'"created": 7', out)
        self.assertIn(b'"index": 1', out)
        # index 0 already finished, should not be injected
        self.assertNotIn(b'[{"index": 0, "delta": {}, "finish_reason": "stop"}]', out)

    def test_non_chat_sse_not_injected(self):
        src = [b"event: ping\n", b"data: {}\n", b"\n"]
        out, res, _ = run(src)
        self.assertFalse(res["injected"])
        self.assertEqual(out, b"event: ping\ndata: {}\n\n")


class TestArgs(unittest.TestCase):
    def test_flags_override_env(self):
        env = {
            "UPSTREAM_BASE_URL": "https://env.example/v1",
            "LISTEN_HOST": "0.0.0.0",
            "LISTEN_PORT": "9999",
        }
        with patch.dict(os.environ, env, clear=True):
            args = parse_args(
                ["--upstream", "https://flag.example/v1/", "--host", "127.0.0.2", "--port", "8789"]
            )
        self.assertEqual(args.upstream, "https://flag.example/v1")
        self.assertEqual(args.host, "127.0.0.2")
        self.assertEqual(args.port, 8789)

    def test_env_and_defaults(self):
        with patch.dict(os.environ, {"UPSTREAM_BASE_URL": "https://env.example/v1/"}, clear=True):
            args = parse_args([])
        self.assertEqual(args.upstream, "https://env.example/v1")
        self.assertEqual(args.host, "127.0.0.1")
        self.assertEqual(args.port, 8788)

    def test_missing_upstream_errors(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(SystemExit):
                parse_args([])

    def test_invalid_port_errors(self):
        with patch.dict(os.environ, {"UPSTREAM_BASE_URL": "https://env.example/v1"}, clear=True):
            with self.assertRaises(SystemExit):
                parse_args(["--port", "70000"])


if __name__ == "__main__":
    unittest.main()
