import unittest
from unittest import mock

from harness.adapters.http import Response
from harness.adapters.librechat import LibreChat, Session
from harness.lc_scenarios import KINDS, RESIDUE_PROBES, SCENARIOS


class RegistryTest(unittest.TestCase):
    def test_every_scenario_names_a_known_kind_operation_and_resource(self):
        for name, scenario in SCENARIOS.items():
            self.assertIn(scenario.kind, KINDS, name)
            self.assertRegex(scenario.operation, r"^R[1-9]$", name)
            self.assertTrue(set(scenario.revoked) <= {"doc", "model", "prompt", "chat"}, name)

    def test_direct_kinds_have_no_residue_baseline(self):
        for name, kind in KINDS.items():
            if name != "memory":
                self.assertNotIn(kind.baseline_probe, RESIDUE_PROBES, name)


class ChatTest(unittest.TestCase):
    session = Session("u1", "u1@example.test", "tok")

    def chat_with(self, *responses):
        lc = LibreChat("http://127.0.0.1:1")
        with mock.patch.object(lc, "request", side_effect=responses) as request:
            return lc.chat(self.session, "agent_x", "hi"), request

    def test_refusal_status_is_returned_without_reading_a_stream(self):
        (resp, convo, message), request = self.chat_with(Response(403, '{"error":"Forbidden"}'))
        self.assertEqual((resp.status, convo, message), (403, None, None))
        self.assertEqual(request.call_count, 1)

    def test_streamed_refusal_is_returned_as_is(self):
        (resp, convo, _), _ = self.chat_with(Response(200, 'event: error\ndata: {"message":"no"}\n\n'))
        self.assertEqual((resp.status, convo), (200, None))
        self.assertIn("event: error", resp.body)

    def test_started_turn_reads_its_stream(self):
        start = Response(200, '{"streamId":"s1","conversationId":"c1","responseMessageId":"m1"}')
        (resp, convo, message), request = self.chat_with(start, Response(200, "data: done"))
        self.assertEqual((resp.body, convo, message), ("data: done", "c1", "m1"))
        self.assertEqual(request.call_args.args[:2], ("GET", "/api/agents/chat/stream/s1"))


if __name__ == "__main__":
    unittest.main()
