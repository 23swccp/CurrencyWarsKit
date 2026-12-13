"""自动连接仅使用模拟窗口和服务。"""
import unittest
from unittest.mock import patch

import game_window
import service


class AutoConnectTests(unittest.TestCase):
    def test_only_game_process_on_unity_window(self):
        entries = [{"class_name": "Chrome_WidgetWin_1", "title": "崩坏：星穹铁道", "hwnd": 1},
                   {"class_name": "UnityWndClass", "title": "其他游戏", "hwnd": 2},
                   {"class_name": "UnityWndClass", "title": "Honkai: Star Rail", "hwnd": 3}]
        with patch("game_window.is_game_process", side_effect=lambda hwnd: hwnd == 3):
            self.assertEqual(game_window.find_game(entries), 3)
            with self.assertRaisesRegex(RuntimeError, "未找到"):
                game_window.find_game(entries[:2])
        with patch("game_window.is_game_process", side_effect=PermissionError()):
            with self.assertRaisesRegex(RuntimeError, "权限"):
                game_window.find_game(entries)
        with patch("game_window.is_game_process", return_value=True):
            with self.assertRaisesRegex(RuntimeError, "多个"):
                game_window.find_game(entries)

    def test_auto_start_reuse_or_reject_another_service(self):
        connected = {"result": "success", "status": "idle", "connected": True, "hwnd": 321}
        with (patch("service.init_maa"), patch("service.windows", return_value={"windows": []}),
              patch("game_window.find_game", return_value=321), patch("service.status") as status,
              patch("service.start", return_value=connected) as start):
            status.return_value = {"result": "failed", "message": "无法查询服务"}
            self.assertEqual(service.connect_game()["result"], "failed")
            start.assert_not_called()
            status.return_value = {"result": "success", "status": "stopped"}
            self.assertEqual(service.connect_game(), connected)
            start.assert_called_once_with(321, "framepool", "foreground")
            status.return_value = connected
            self.assertEqual(service.connect_game(), connected)
            for changed in ({"hwnd": 456}, {"connected": False}, {"status": "busy"}, {"status": "stopping"}):
                status.return_value = {**connected, **changed}
                with self.assertRaises(RuntimeError):
                    service.connect_game()
            self.assertEqual(start.call_count, 1)
