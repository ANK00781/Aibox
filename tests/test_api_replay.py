import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.models import LLMRequest, Message, ProviderSpec
from app.providers.api_replay import ApiReplayProvider


class _FakeAI(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("content-length", "0") or "0")
        self.rfile.read(length)
        if self.path == "/sse":
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            for piece in ("Hello ", "world"):
                payload = {"choices": [{"delta": {"content": piece}}]}
                self.wfile.write(f"data: {json.dumps(payload)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            body = json.dumps({"choices": [{"message": {"content": "JSON reply"}}]}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)


class ApiReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeAI)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _provider(self, path, response):
        adapter = {
            "request": {
                "url": f"http://127.0.0.1:{self.port}{path}",
                "method": "POST",
                "headers": {"content-type": "application/json"},
                "body": {"messages": "{{messages}}"},
                "stream": response.get("mode") == "sse",
            },
            "response": response,
        }
        return ApiReplayProvider(ProviderSpec(name="Fake"), adapter)

    def _req(self):
        return LLMRequest(messages=[Message("user", "hi")])

    def test_sse_stream(self):
        provider = self._provider(
            "/sse",
            {"mode": "sse", "delta_path": "choices.0.delta.content", "done_marker": "[DONE]"},
        )
        text = "".join(provider.stream(self._req()))
        self.assertEqual(text, "Hello world")

    def test_json_complete(self):
        provider = self._provider(
            "/json",
            {"mode": "json", "text_path": "choices.0.message.content"},
        )
        self.assertEqual(provider.complete(self._req()), "JSON reply")

    def test_capture_to_replay_pipeline(self):
        """A HAR-inferred adapter should drive the real ApiReplayProvider."""
        from app.capture import har_infer

        sse_body = (
            'data: {"choices":[{"delta":{"content":"Hello "}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"world"}}]}\n\n'
            "data: [DONE]\n\n"
        )
        entry = {
            "request": {
                "method": "POST",
                "url": f"http://127.0.0.1:{self.port}/sse",
                "headers": [{"name": "content-type", "value": "application/json"}],
                "postData": {
                    "mimeType": "application/json",
                    "text": json.dumps(
                        {"messages": [{"role": "user", "content": "hi"}], "stream": True}
                    ),
                },
            },
            "response": {
                "status": 200,
                "content": {"mimeType": "text/event-stream", "text": sse_body},
            },
        }
        adapter = har_infer.build_adapter(entry, name="Fake")
        self.assertEqual(adapter["response"]["mode"], "sse")
        provider = ApiReplayProvider(ProviderSpec(name="Fake"), adapter)
        self.assertEqual("".join(provider.stream(self._req())), "Hello world")


if __name__ == "__main__":
    unittest.main()
