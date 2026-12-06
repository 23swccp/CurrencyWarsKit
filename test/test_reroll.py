import unittest
from flow.reroll import checkpoint


class RerollTests(unittest.TestCase):
    def test_checkpoint(self):
        for node, health, decision in [("1-9", None, "advance"), ("2-3", 60, "success"),
                                       ("2-3", 59, "restart"), ("2-3", None, "uncertain"),
                                       (None, 80, "uncertain"), ("2-4", 80, "uncertain")]:
            with self.subTest(node=node, health=health):
                scene = {"screen": "备战", "node": node, "health": health}
                self.assertEqual(checkpoint(scene, (2, 3), 60)[0], decision)

    def test_service_reroll_protocol(self):
        from io import StringIO
        from unittest.mock import Mock, patch
        import json
        import service
        from flow.reroll import reroll

        for health, outcome in [(62, "success"), (42, "failed"), (None, "uncertain")]:
            session = service.Session(12, "framepool")
            session.observe = Mock(return_value={"screen": "备战", "node": "2-3",
                                                 "health": health, "screenshot": "2.png"})
            child = Mock(stdout=StringIO(json.dumps({"attempt": 1, "kind": "checkpoint"}) + "\n"))
            with self.subTest(health=health), patch.dict("os.environ", CW_SRA_ROOT="SRA"), \
                    patch("flow.reroll.subprocess.Popen", return_value=child), \
                    self.assertLogs("cw", level="INFO") as logs:
                result = session.run("reroll", lambda: reroll(session, {
                    "node": "2-3", "minimum": 60, "attempts": 1}))
                self.assertEqual(result["result"], outcome)
                self.assertEqual(result["screenshot"], "2.png")
                self.assertIn(result["message"], logs.output[-1])
                child.kill.assert_called_once()
                self.assertEqual(child.stdin.write.call_count, 1)

    def test_service_advances_and_restarts_before_handoff(self):
        from io import StringIO
        from unittest.mock import Mock, patch
        import json
        import service
        from flow.reroll import reroll

        session = service.Session(12, "framepool")
        session.observe = Mock(side_effect=[
            {"screen": "备战", "node": node, "health": health}
            for node, health in [("1-9", 70), ("2-3", 50), ("2-3", 65)]
        ])
        events = [{"attempt": attempt, "kind": "checkpoint"} for attempt in (1, 1, 2)]
        child = Mock(stdout=StringIO("".join(json.dumps(event) + "\n" for event in events)))
        with patch.dict("os.environ", CW_SRA_ROOT="SRA"), patch("flow.reroll.subprocess.Popen", return_value=child):
            result = session.run("reroll", lambda: reroll(session, {"node": "2-3", "minimum": 60, "attempts": 2}))
        self.assertEqual((result["result"], result["attempt"]), ("success", 2))
        self.assertEqual([json.loads(call.args[0]) for call in child.stdin.write.call_args_list[1:]],
                         ["advance", "restart"])
        self.assertIsNone(session.reroll_process)
