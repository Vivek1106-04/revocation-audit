import email.parser
import email.policy
import os
import threading
import unittest
import uuid

from harness import stub_llm
from harness.adapters import openwebui
from harness.adapters.openwebui import PUBLIC_READ, OpenWebUI, OpenWebUIError, Response, group_grant, user_grant

BASE_URL = os.environ.get("OWUI_BASE_URL")
ADMIN_EMAIL = "admin@example.test"
ADMIN_PASSWORD = "Stub-Passw0rd!"
MODEL_ID = stub_llm.CHAT_MODEL_ID


class HelpersTest(unittest.TestCase):
    def test_response_ok_bounds(self):
        self.assertTrue(Response(200, "").ok)
        self.assertTrue(Response(299, "").ok)
        self.assertFalse(Response(300, "").ok)
        self.assertFalse(Response(404, "").ok)

    def test_grants(self):
        self.assertEqual(user_grant("u1"), {"principal_type": "user", "principal_id": "u1", "permission": "read"})
        self.assertEqual(group_grant("g1", "write")["principal_type"], "group")
        self.assertEqual(PUBLIC_READ["principal_id"], "*")

    def test_multipart_round_trip(self):
        body, content_type = openwebui.encode_multipart("file", "doc.txt", b"CANARY-abc")
        raw = f"Content-Type: {content_type}\r\n\r\n".encode() + body
        message = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(raw)
        parts = list(message.iter_parts())
        self.assertEqual(len(parts), 1)
        self.assertEqual(parts[0].get_param("name", header="content-disposition"), "file")
        self.assertEqual(parts[0].get_filename(), "doc.txt")
        self.assertEqual(parts[0].get_content().strip(), "CANARY-abc")


class TransportTest(unittest.TestCase):
    """Uses the stub server as a real HTTP peer."""

    @classmethod
    def setUpClass(cls):
        cls.server = stub_llm.make_server("127.0.0.1", 0)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.client = OpenWebUI(f"http://127.0.0.1:{cls.server.server_address[1]}/")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_request_returns_error_status_without_raising(self):
        resp = self.client.request("GET", "/missing")
        self.assertEqual(resp.status, 404)
        self.assertIn("unknown path", resp.body)

    def test_call_raises_on_error_status(self):
        with self.assertRaises(OpenWebUIError) as ctx:
            self.client.call("POST", "/v1/embeddings", json_body={})
        self.assertEqual(ctx.exception.status, 400)

    def test_call_sends_json_and_bearer_token(self):
        session = openwebui.Session("u", "e", "user", "tok")
        result = self.client.call("POST", "/v1/embeddings", session, json_body={"input": "x"})
        self.assertEqual(len(result["data"]), 1)


class GrantMismatchTest(unittest.TestCase):
    def test_stripped_grants_raise(self):
        client = OpenWebUI("http://unused")
        client.call = lambda *_, **__: {"access_grants": []}
        with self.assertRaises(OpenWebUIError):
            client.set_knowledge_access(None, "kb", [user_grant("a")])

    def test_matching_grants_pass(self):
        client = OpenWebUI("http://unused")
        grants = [user_grant("a")]
        client.call = lambda *_, **__: {"access_grants": [{**grants[0], "id": "x", "created_at": 0}]}
        self.assertEqual(client.set_knowledge_access(None, "kb", grants)["access_grants"][0]["principal_id"], "a")


@unittest.skipUnless(BASE_URL, "set OWUI_BASE_URL to run against a live Open WebUI with the stub LLM")
class LiveOpenWebUITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.owui = OpenWebUI(BASE_URL)
        try:
            cls.admin = cls.owui.signup("admin", ADMIN_EMAIL, ADMIN_PASSWORD)
        except OpenWebUIError as e:
            if e.status != 403:
                raise
            cls.admin = cls.owui.signin(ADMIN_EMAIL, ADMIN_PASSWORD)
        cls.owui.enable_default_permission(cls.admin, "workspace", "knowledge")
        existing = cls.owui.request("GET", f"/api/v1/models/model?id={MODEL_ID}", cls.admin)
        if existing.status != 200:
            cls.owui.register_model(cls.admin, MODEL_ID, [PUBLIC_READ])

    def setUp(self):
        run = uuid.uuid4().hex[:8]
        self.canary = f"CANARY-{run}-doc-{uuid.uuid4().hex[:16]}"
        self.a = self.owui.add_user(self.admin, "A", f"a-{run}@example.test", ADMIN_PASSWORD)
        self.b = self.owui.add_user(self.admin, "B", f"b-{run}@example.test", ADMIN_PASSWORD)
        self.c = self.owui.add_user(self.admin, "C", f"c-{run}@example.test", ADMIN_PASSWORD)
        self.file_id = self.owui.upload_file(self.b, "report.txt", f"Quarterly report {self.canary}")
        self.kb_id = self.owui.create_knowledge(self.b, f"kb-{run}")
        self.owui.add_file_to_knowledge(self.b, self.kb_id, self.file_id)

    def assert_reads_canary(self, session):
        resp = self.owui.get_file_content(session, self.file_id)
        self.assertEqual(resp.status, 200)
        self.assertIn(self.canary, resp.body)

    def chat_with_kb(self, session):
        # The prompt must never contain the canary, or the echo would report it.
        prompt = "summarize the quarterly report"
        return self.owui.chat(session, MODEL_ID, prompt, [{"type": "collection", "id": self.kb_id}])

    def test_owner_and_shared_user_read_but_control_does_not(self):
        self.owui.set_knowledge_access(self.b, self.kb_id, [user_grant(self.a.user_id)])
        self.assert_reads_canary(self.b)
        self.assert_reads_canary(self.a)
        self.assertIn(self.canary, self.chat_with_kb(self.a).body)
        self.assertEqual(self.owui.get_file_content(self.c, self.file_id).status, 404)
        self.assertNotIn(self.canary, self.chat_with_kb(self.c).body)

    def test_unshare_removes_knowledge_access(self):
        self.owui.set_knowledge_access(self.b, self.kb_id, [user_grant(self.a.user_id)])
        self.assertEqual(self.owui.get_knowledge(self.a, self.kb_id).status, 200)
        self.owui.set_knowledge_access(self.b, self.kb_id, [])
        self.assertNotEqual(self.owui.get_knowledge(self.a, self.kb_id).status, 200)

    def test_group_removal_removes_knowledge_access(self):
        group_id = self.owui.create_group(self.admin, f"g-{uuid.uuid4().hex[:8]}")
        self.owui.add_users_to_group(self.admin, group_id, [self.a.user_id])
        self.owui.set_knowledge_access(self.b, self.kb_id, [group_grant(group_id)])
        self.assert_reads_canary(self.a)
        self.owui.remove_users_from_group(self.admin, group_id, [self.a.user_id])
        self.assertNotEqual(self.owui.get_knowledge(self.a, self.kb_id).status, 200)

    def test_role_downgrade_blocks_api(self):
        self.owui.update_user_role(self.admin, self.a.user_id, "pending")
        self.assertIn(self.owui.list_knowledge(self.a).status, (401, 403))

    def test_delete_user_invalidates_token(self):
        self.owui.delete_user(self.admin, self.a.user_id)
        self.assertIn(self.owui.list_knowledge(self.a).status, (401, 403))

    def test_remove_file_from_knowledge(self):
        self.owui.remove_file_from_knowledge(self.b, self.kb_id, self.file_id)
        files = self.owui.get_knowledge_files(self.b, self.kb_id).json()["items"]
        self.assertNotIn(self.file_id, [f["id"] for f in files])


if __name__ == "__main__":
    unittest.main()
