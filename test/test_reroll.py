import unittest
from unittest.mock import Mock, patch

from flow.checkpoint import checkpoint
import service


class RerollTests(unittest.TestCase):
    def test_checkpoint(self):
        for node, health, decision in [("1-9", None, "advance"), ("2-3", 60, "success"),
                                       ("2-3", 59, "restart"), ("2-3", None, "uncertain"),
                                       (None, 80, "uncertain"), ("2-4", 80, "uncertain")]:
            with self.subTest(node=node, health=health):
                scene = {"screen": "备战", "node": node, "health": health}
                self.assertEqual(checkpoint(scene, (2, 3), 60)[0], decision)

    def test_both_routes_use_project_flow_under_session_lock(self):
        data = {"node": "2-3", "minimum": 60, "attempts": 2, "affix": "", "environment": ""}
        for name in ("reroll", "native-reroll"):
            session = service.Session(12, "framepool")
            session.run = Mock(side_effect=lambda _name, action: action())
            with self.subTest(route=name), patch("flow.native_reroll.run", return_value={"result": "success"}) as run:
                result = service.ROUTES["/" + name](session, data)
            self.assertEqual(result["result"], "success")
            run.assert_called_once_with(session, data)
            self.assertEqual(session.run.call_args.args[0], name)
