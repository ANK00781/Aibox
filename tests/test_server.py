import json
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

from app.server import Handler


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.server.daemon_threads = True
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def test_health(self):
        with urllib.request.urlopen(self._url("/api/health")) as resp:
            data = json.loads(resp.read())
        self.assertTrue(data["ok"])
        self.assertIn("Mock Alpha", data["active"])

    def test_providers(self):
        with urllib.request.urlopen(self._url("/api/providers")) as resp:
            data = json.loads(resp.read())
        self.assertGreaterEqual(data["count_active"], 3)

    def test_index_served(self):
        with urllib.request.urlopen(self._url("/")) as resp:
            body = resp.read().decode()
        self.assertIn("AI Aggregator", body)

    def test_chat_sse(self):
        req = urllib.request.Request(
            self._url("/api/chat"),
            data=json.dumps({"prompt": "hello there", "strategy": "single"}).encode(),
            headers={"content-type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode()
        events = []
        for block in raw.split("\n\n"):
            for line in block.split("\n"):
                if line.startswith("data:"):
                    payload = line[5:].strip()
                    if payload and payload != "{}":
                        events.append(json.loads(payload))
        types = [e["type"] for e in events]
        self.assertIn("route", types)
        self.assertIn("final", types)
        final = next(e for e in events if e["type"] == "final")
        self.assertIn("hello there", final["text"])


if __name__ == "__main__":
    unittest.main()
