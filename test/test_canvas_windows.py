"""Windows 桌面画布的实际重绘检查，需显式启用并保持窗口可见。"""
import os
import subprocess
import sys
import unittest


@unittest.skipUnless(os.environ.get("CW_TEST_WINDOWS_RENDER") == "1", "需要可见的 Windows 桌面")
class CanvasWindowsTests(unittest.TestCase):
    def test_dragged_card_leaves_no_pixels_after_repaint(self):
        script = r'''
from PIL import ImageChops, ImageGrab
from PySide6.QtCore import QPointF
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from opening_editor import Editor

app = QApplication([])
editor = Editor()
editor.show()
QTest.qWait(500)
viewport = editor.canvas.viewport()
card = editor.cards["affix"]
card.setSelected(True)
top_left = viewport.mapToGlobal(viewport.rect().topLeft())
box = (top_left.x(), top_left.y(), top_left.x() + viewport.width(), top_left.y() + viewport.height())
initial = ImageGrab.grab(bbox=box)
for _ in range(25):
    card.setPos(card.pos() + QPointF(3, 2))
    app.processEvents()
    QTest.qWait(10)
QTest.qWait(200)
before = ImageGrab.grab(bbox=box)
viewport.repaint()
app.processEvents()
QTest.qWait(100)
after = ImageGrab.grab(bbox=box)
editor.dirty = False
editor.close()
if ImageChops.difference(initial, before).getbbox() is None:
    raise SystemExit("移动前后画面没有变化，请检查窗口是否可见")
if ImageChops.difference(before, after).getbbox() is not None:
    raise SystemExit("移动后画布与完整重绘后的画面不同")
'''
        env = os.environ.copy()
        env["QT_QPA_PLATFORM"] = "windows"
        env["QT_SCALE_FACTOR"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        # 防：窗口弹出未预料的模态对话框时测试进程一直等待。
        result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
