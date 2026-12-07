import unittest
from unittest.mock import Mock, patch

import service


class AutoAdvanceTests(unittest.TestCase):
    def session(self):
        session = service.Session(1, "framepool")
        session.controller = Mock()
        session.preparation = Mock()
        session.save_image = Mock(return_value={"screenshot": "frame.png"})
        session.finish_battle = Mock(return_value={"result": "success", "screen": "备战"})
        session.battle = Mock()
        session.battle.current.return_value = {"screen": "战斗"}
        session.battle.observe.side_effect = [{"result": "success", "screen": "战斗"},
                                              {"result": "success", "screen": "本场结算"}]
        return session

    def test_battle_monitoring_then_continue(self):
        session = self.session()
        started = {"result": "success", "screen": "战斗", "steps": [{"step": "start-battle", "result": "success"}]}
        with patch("flow.auto_advance.round_once", return_value=started), \
                patch("flow.auto_advance.capture", side_effect=["battle", "settlement"]), \
                patch("flow.auto_advance.sleep"):
            result = service.auto_advance(session, {})
        session.battle.sample_progress.assert_called_once_with("battle", session.preparation, hwnd=1)
        session.finish_battle.assert_called_once_with("settlement", stop_at_entry=True)
        self.assertEqual(result["screen"], "备战")
        self.assertEqual(result["steps"][-1], {"step": "continue-battle", "result": "success"})

    def test_monitor_error_stops_and_logs_reason(self):
        session = self.session()
        session.battle.fail.return_value = "战斗监测出错：OSError: 截图失败"
        started = {"result": "success", "screen": "战斗", "steps": []}
        with patch("flow.auto_advance.round_once", return_value=started), \
                patch("flow.auto_advance.capture", side_effect=OSError("截图失败")), \
                self.assertLogs("cw", level="WARNING") as logs:
            result = service.auto_advance(session, {})
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("截图失败", logs.output[0])
        session.finish_battle.assert_not_called()

    def test_uncertain_settlement_stops_without_clicking(self):
        session = self.session()
        session.battle.current.return_value = {"screen": "本场结算"}
        session.battle.recognize.return_value = {"result": "uncertain", "screen": "未知"}
        started = {"result": "success", "screen": "本场结算", "steps": []}
        with patch("flow.auto_advance.round_once", return_value=started), \
                patch("flow.auto_advance.capture", return_value="unknown"):
            result = service.auto_advance(session, {})
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(result["screenshot"], "frame.png")
        session.finish_battle.assert_not_called()

    def test_stop_after_capture_does_not_continue_battle(self):
        from flow.auto_advance import run
        session = self.session()
        def observe(_image):
            session.stopping = True
            return {"result": "success", "screen": "本场结算"}
        session.battle.observe.side_effect = observe
        started = {"result": "success", "screen": "战斗", "steps": []}
        with patch("flow.auto_advance.round_once", return_value=started), \
                patch("flow.auto_advance.capture", return_value="settlement"):
            result = run(session)
        self.assertEqual(result["result"], "failed")
        session.finish_battle.assert_not_called()
