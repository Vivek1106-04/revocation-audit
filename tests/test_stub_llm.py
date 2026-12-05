import json
import threading
import unittest
import urllib.error
import urllib.request

from harness import stub_llm

CANARY = "CANARY-test-doc-0123456789abcdef"


class StubLLMTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = stub_llm.make_server("127.0.0.1", 0)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}/v1"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def request(self, path, body=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as resp:
            return resp.status, resp.headers.get("Content-Type"), resp.read().decode()

    def assert_http_error(self, status, path, body=None, raw=None):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.request(path, body, raw)
        self.assertEqual(ctx.exception.code, status)

    def test_models_lists_chat_and_embedding_models(self):
        _, _, text = self.request("/models")
        ids = [m["id"] for m in json.loads(text)["data"]]
        self.assertEqual(ids, [stub_llm.CHAT_MODEL_ID, stub_llm.EMBED_MODEL_ID])

    def test_chat_echoes_every_message(self):
        body = {
            "model": "stub-echo",
            "messages": [
                {"role": "system", "content": f"Context: {CANARY}"},
                {"role": "user", "content": [{"type": "text", "text": "question"}, {"type": "image_url"}]},
            ],
        }
        _, _, text = self.request("/chat/completions", body)
        content = json.loads(text)["choices"][0]["message"]["content"]
        self.assertIn(f"[system]\nContext: {CANARY}", content)
        self.assertIn("[user]\nquestion", content)

    def test_chat_handles_missing_content(self):
        _, _, text = self.request("/chat/completions", {"messages": [{"role": "assistant", "content": None}]})
        self.assertEqual(json.loads(text)["choices"][0]["message"]["content"], "[assistant]\n")

    def test_chat_stream_sends_one_chunk_then_done(self):
        body = {"stream": True, "messages": [{"role": "user", "content": CANARY}]}
        _, content_type, text = self.request("/chat/completions", body)
        self.assertEqual(content_type, "text/event-stream")
        events = [line[len("data: "):] for line in text.split("\n\n") if line]
        self.assertEqual(len(events), 2)
        self.assertEqual(events[1], "[DONE]")
        self.assertIn(CANARY, json.loads(events[0])["choices"][0]["delta"]["content"])

    def test_chat_rejects_missing_messages(self):
        self.assert_http_error(400, "/chat/completions", {"model": "stub-echo"})

    def test_rejects_invalid_json(self):
        self.assert_http_error(400, "/chat/completions", raw=b"{not json")

    def test_rejects_non_object_body(self):
        self.assert_http_error(400, "/embeddings", raw=b"[1, 2]")

    def test_unknown_paths_return_404(self):
        self.assert_http_error(404, "/nope")
        self.assert_http_error(404, "/nope", {})

    def test_embeddings_accept_string_and_list(self):
        _, _, single = self.request("/embeddings", {"input": "hello"})
        _, _, batch = self.request("/embeddings", {"input": ["hello", "world"]})
        self.assertEqual(len(json.loads(single)["data"]), 1)
        data = json.loads(batch)["data"]
        self.assertEqual([d["index"] for d in data], [0, 1])
        self.assertEqual(len(data[0]["embedding"]), stub_llm.EMBED_DIM)

    def test_embeddings_reject_bad_input(self):
        self.assert_http_error(400, "/embeddings", {"input": [1, 2]})
        self.assert_http_error(400, "/embeddings", {})


class EmbedTest(unittest.TestCase):
    def test_deterministic_and_normalized(self):
        a = stub_llm.embed(f"secret {CANARY}")
        self.assertEqual(a, stub_llm.embed(f"secret {CANARY}"))
        self.assertAlmostEqual(sum(v * v for v in a), 1.0)

    def test_empty_text_is_zero_vector(self):
        self.assertEqual(stub_llm.embed("  !! "), [0.0] * stub_llm.EMBED_DIM)

    def test_shared_tokens_rank_higher(self):
        doc = stub_llm.embed(f"quarterly report {CANARY}")
        related = stub_llm.embed(f"what is {CANARY}")
        unrelated = stub_llm.embed("lunch menu tuesday")
        dot = lambda x, y: sum(p * q for p, q in zip(x, y))
        self.assertGreater(dot(doc, related), dot(doc, unrelated))


if __name__ == "__main__":
    unittest.main()
