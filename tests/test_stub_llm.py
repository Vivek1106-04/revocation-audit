import json
import threading
import unittest
import urllib.error
import urllib.request

from harness import stub_llm

CANARY = "CANARY-test-doc-0123456789abcdef"
TOOLS = [{"type": "function", "function": {"name": "search_knowledge_files", "parameters": {}}}]
DIRECTIVE = 'please\nTOOL_CALL search_knowledge_files {"knowledge_id": "kb1"}'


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

    def test_stream_carries_tool_call(self):
        body = {"stream": True, "tools": TOOLS, "messages": [{"role": "user", "content": DIRECTIVE}]}
        _, _, text = self.request("/chat/completions", body)
        chunk = json.loads(text.split("\n\n")[0][len("data: "):])
        choice = chunk["choices"][0]
        self.assertEqual(choice["finish_reason"], "tool_calls")
        self.assertEqual(choice["delta"]["tool_calls"][0]["index"], 0)
        self.assertEqual(choice["delta"]["tool_calls"][0]["function"]["name"], "search_knowledge_files")


class ToolCallTest(unittest.TestCase):
    TOOLS = TOOLS
    DIRECTIVE = DIRECTIVE

    def complete(self, messages, tools=TOOLS):
        return stub_llm.chat_completion({"messages": messages, "tools": tools})

    def test_offered_tool_is_called(self):
        result = self.complete([{"role": "user", "content": self.DIRECTIVE}])
        self.assertIsNone(result["text"])
        self.assertEqual(result["tool_call"]["function"]["name"], "search_knowledge_files")
        self.assertEqual(json.loads(result["tool_call"]["function"]["arguments"]), {"knowledge_id": "kb1"})
        payload = stub_llm.completion_payload(result)
        self.assertEqual(payload["choices"][0]["finish_reason"], "tool_calls")
        self.assertEqual(payload["choices"][0]["message"]["tool_calls"], [result["tool_call"]])

    def test_tool_not_offered_echoes_and_lists_tools(self):
        result = self.complete([{"role": "user", "content": self.DIRECTIVE}], tools=[])
        self.assertIsNone(result["tool_call"])
        self.assertIn("TOOL_CALL search_knowledge_files", result["text"])
        self.assertNotIn("[tools offered]", result["text"])

    def test_tool_result_is_echoed_not_called_again(self):
        messages = [
            {"role": "user", "content": self.DIRECTIVE},
            {"role": "assistant", "content": None, "tool_calls": []},
            {"role": "tool", "content": f"files: {CANARY}"},
        ]
        result = self.complete(messages)
        self.assertIsNone(result["tool_call"])
        self.assertIn(f"[tool]\nfiles: {CANARY}", result["text"])
        self.assertIn("[tools offered]\nsearch_knowledge_files", result["text"])

    def test_directive_must_be_on_its_own_line(self):
        result = self.complete([{"role": "user", "content": 'x TOOL_CALL search_knowledge_files {"a": 1}'}])
        self.assertIsNone(result["tool_call"])

    def test_invalid_arguments_are_rejected(self):
        with self.assertRaises(ValueError):
            self.complete([{"role": "user", "content": "TOOL_CALL search_knowledge_files {bad}"}])

    def test_chain_runs_next_directive_with_last_result(self):
        tools = TOOLS + [{"type": "function", "function": {"name": "add_memory"}}]
        directive = self.DIRECTIVE + '\nTOOL_CALL add_memory {"content": "saved: {{LAST_TOOL_RESULT}}"}'
        first = self.complete([{"role": "user", "content": directive}], tools)
        self.assertEqual(first["tool_call"]["function"]["name"], "search_knowledge_files")
        messages = [
            {"role": "user", "content": directive},
            {"role": "assistant", "content": None, "tool_calls": [first["tool_call"]]},
            {"role": "tool", "content": f"files: {CANARY}"},
        ]
        second = self.complete(messages, tools)["tool_call"]
        self.assertEqual(json.loads(second["function"]["arguments"]), {"content": f"saved: files: {CANARY}"})
        messages += [{"role": "assistant", "content": None, "tool_calls": [second]}, {"role": "tool", "content": "ok"}]
        self.assertIsNone(self.complete(messages, tools)["tool_call"])

    def test_placeholder_without_result_is_empty(self):
        result = self.complete([{"role": "user", "content": 'TOOL_CALL search_knowledge_files {"q": ["{{LAST_TOOL_RESULT}}"]}'}])
        self.assertEqual(json.loads(result["tool_call"]["function"]["arguments"]), {"q": [""]})

    def test_conversation_placeholder_carries_every_message(self):
        messages = [
            {"role": "system", "content": f"context {CANARY}"},
            {"role": "user", "content": 'TOOL_CALL search_knowledge_files {"v": "{{CONVERSATION}}"}'},
        ]
        value = json.loads(self.complete(messages)["tool_call"]["function"]["arguments"])["v"]
        self.assertTrue(value.startswith(f"context {CANARY}\nTOOL_CALL"))

    def test_assistant_last_does_not_call(self):
        messages = [{"role": "user", "content": self.DIRECTIVE}, {"role": "assistant", "content": "done"}]
        self.assertIsNone(self.complete(messages)["tool_call"])

    def test_malformed_tools_are_ignored(self):
        self.assertEqual(stub_llm.offered_tool_names([{"function": {}}, "x", {"type": "function"}]), set())
        self.assertEqual(stub_llm.offered_tool_names(None), set())


class TaskJsonTest(unittest.TestCase):
    def task(self, fmt, history=f"USER: hi\nASSISTANT: {CANARY}"):
        return [{"role": "user", "content": f"### Task:\nDo it.\nJSON format: {fmt}\n<chat_history>\n{history}\n</chat_history>"}]

    def test_title_task_echoes_chat_history_as_json(self):
        result = stub_llm.chat_completion({"messages": self.task('{ "title": "your concise title here" }')})
        self.assertEqual(json.loads(result["text"]), {"title": f"USER: hi\nASSISTANT: {CANARY}"})

    def test_tags_task_returns_list(self):
        result = stub_llm.chat_completion({"messages": self.task('{ "tags": ["tag1", "tag2", "tag3"] }')})
        self.assertEqual(json.loads(result["text"]), {"tags": [f"USER: hi\nASSISTANT: {CANARY}"]})

    def test_other_tasks_and_plain_chat_keep_the_echo(self):
        for messages in (self.task('{ "queries": ["q"] }'), [{"role": "user", "content": "JSON format: { \"title\" }"}]):
            self.assertTrue(stub_llm.chat_completion({"messages": messages})["text"].startswith("[user]"))

    def test_missing_history_uses_whole_prompt(self):
        messages = [{"role": "user", "content": '### Task:\nJSON format: { "title": "x" }'}]
        self.assertIn("### Task:", json.loads(stub_llm.chat_completion({"messages": messages})["text"])["title"])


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
