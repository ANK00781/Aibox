import json
import unittest

from app.capture import har_infer


def har(entries):
    return {"log": {"entries": entries}}


def entry(method, url, body=None, resp_text="", resp_mime="application/json", headers=None):
    req = {
        "method": method,
        "url": url,
        "headers": headers or [],
    }
    if body is not None:
        req["postData"] = {"mimeType": "application/json", "text": json.dumps(body)}
    return {
        "request": req,
        "response": {"status": 200, "content": {"mimeType": resp_mime, "text": resp_text}},
    }


SSE_TEXT = (
    'data: {"choices":[{"delta":{"content":"Hel"}}]}\n\n'
    'data: {"choices":[{"delta":{"content":"lo"}}]}\n\n'
    "data: [DONE]\n\n"
)
JSON_TEXT = json.dumps({"choices": [{"message": {"content": "Hi there, full answer"}}]})

CHAT_HEADERS = [
    {"name": "content-type", "value": "application/json"},
    {"name": "user-agent", "value": "Mozilla/5.0"},
    {"name": "cookie", "value": "session=secret"},
    {"name": "content-length", "value": "42"},
    {"name": "sec-fetch-site", "value": "same-origin"},
]


class InferTests(unittest.TestCase):
    def test_sse_adapter(self):
        e = entry(
            "POST",
            "https://chat.example.com/api/chat",
            body={"model": "x", "messages": [{"role": "user", "content": "hi"}], "stream": True},
            resp_text=SSE_TEXT,
            resp_mime="text/event-stream",
            headers=CHAT_HEADERS,
        )
        adapter = har_infer.build_adapter(e, name="Example")
        self.assertEqual(adapter["response"]["mode"], "sse")
        self.assertEqual(adapter["response"]["delta_path"], "choices.0.delta.content")
        self.assertEqual(adapter["request"]["body"]["messages"], "{{messages}}")
        self.assertTrue(adapter["request"]["body"]["stream"])
        # volatile/secret headers dropped by default
        self.assertNotIn("cookie", adapter["request"]["headers"])
        self.assertNotIn("content-length", adapter["request"]["headers"])
        self.assertNotIn("sec-fetch-site", adapter["request"]["headers"])
        self.assertIn("content-type", adapter["request"]["headers"])

    def test_keep_auth_retains_cookie(self):
        e = entry(
            "POST",
            "https://chat.example.com/api/chat",
            body={"messages": []},
            resp_text=SSE_TEXT,
            resp_mime="text/event-stream",
            headers=CHAT_HEADERS,
        )
        adapter = har_infer.build_adapter(e, name="Example", keep_auth=True)
        self.assertIn("cookie", adapter["request"]["headers"])

    def test_json_adapter(self):
        e = entry(
            "POST",
            "https://chat.example.com/v1/chat",
            body={"prompt": "hello"},
            resp_text=JSON_TEXT,
        )
        adapter = har_infer.build_adapter(e, name="Example")
        self.assertEqual(adapter["response"]["mode"], "json")
        self.assertEqual(adapter["response"]["text_path"], "choices.0.message.content")
        self.assertEqual(adapter["request"]["body"]["prompt"], "{{prompt}}")

    def test_candidate_ranking(self):
        image = entry("GET", "https://chat.example.com/logo.png")
        chat = entry(
            "POST",
            "https://chat.example.com/api/chat/completions",
            body={"messages": [{"role": "user", "content": "hi"}]},
            resp_text=SSE_TEXT,
            resp_mime="text/event-stream",
        )
        candidates = har_infer.find_candidates(har([image, chat]))
        self.assertEqual(len(candidates), 1)
        self.assertIn("chat", candidates[0].entry["request"]["url"])

    def test_adapter_from_har_errors(self):
        with self.assertRaises(ValueError):
            har_infer.adapter_from_har(har([]))
        c = entry("POST", "https://x/chat", body={"messages": []}, resp_text=JSON_TEXT)
        with self.assertRaises(IndexError):
            har_infer.adapter_from_har(har([c]), index=5)

    def test_flatten(self):
        flat = har_infer.flatten({"a": {"b": [{"c": "x"}]}})
        self.assertEqual(flat["a.b.0.c"], "x")


if __name__ == "__main__":
    unittest.main()
