"""服务日志只在操作边界收集，验证日志线程及现有结果协议。"""

from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from threading import get_ident
import unittest

import service
import service_log


class ThreadCheckedStream(StringIO):
    def __init__(self):
        super().__init__()
        self.writers = []

    def write(self, text):
        self.writers.append(get_ident())
        return super().write(text)


class ServiceLogTests(unittest.TestCase):
    def test_operation_outcomes_are_logged_off_the_calling_thread(self):
        stream = ThreadCheckedStream()
        session = service.Session(17, "framepool")
        outcome = {"result": "uncertain", "reason": "inventory_changed", "message": "库存待核对",
                   "screenshot": "3.png", "ocr": ["识别原文"]}
        with service_log.write_to(stream):
            self.assertEqual(session.run("buy", lambda: outcome), outcome)
            session.run("observe", lambda: {"screen": "备战"})
            session.run("move", lambda: {"screen": "备战"})
        lines = stream.getvalue().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("WARNING cw event=operation operation='buy'", lines[0])
        self.assertIn("result='uncertain'", lines[0])
        self.assertIn("reason='inventory_changed'", lines[0])
        self.assertIn("screenshot='3.png'", lines[0])
        self.assertNotIn("识别原文", lines[0])
        self.assertIn("INFO cw event=operation operation='move'", lines[1])
        self.assertEqual(len(set(stream.writers)), 1)
        self.assertNotIn(get_ident(), stream.writers)

    def test_exception_stack_is_preserved_as_one_log_line(self):
        stream = ThreadCheckedStream()
        session = service.Session(17, "framepool")

        def fail():
            raise RuntimeError("窗口截图失败")

        with self.assertRaisesRegex(RuntimeError, "窗口截图失败"), service_log.write_to(stream):
            session.run("screenshot", fail)

        lines = stream.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn("ERROR cw event=operation operation='screenshot'", lines[0])
        self.assertIn(r"\nTraceback", lines[0])
        self.assertIn("RuntimeError: 窗口截图失败", lines[0])
        self.assertNotIn(get_ident(), stream.writers)

    def test_concurrent_producers_write_each_event_once(self):
        stream = ThreadCheckedStream()

        def publish(sequence):
            service_log.event("fixture", sequence=sequence)

        with service_log.write_to(stream), ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(publish, range(30)))

        entries = [line.split("event=fixture ", 1)[1] for line in stream.getvalue().splitlines()]
        self.assertCountEqual(entries, [f"sequence={index}" for index in range(30)])
        self.assertEqual(len(set(stream.writers)), 1)
