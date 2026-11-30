"""MaaFramework 归档清理只使用临时日志目录。"""

from argparse import Namespace
from contextlib import contextmanager, nullcontext
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, call, patch

import maa_log
import service


NOW = 1_790_000_000
CUTOFF = NOW - 48 * 60 * 60
EXPIRED = "maafw.bak.2026.11.23-19.36.53.81.log"
RECENT = "maafw.bak.2026.11.24-20.37.54.810.log"


def write_log(directory, name, modified):
    path = directory / name
    path.write_text("归档测试", encoding="utf-8")
    os.utime(path, (modified, modified))
    return path


class ArchiveTests(unittest.TestCase):
    def test_prunes_only_archives_older_than_48_hours(self):
        with TemporaryDirectory() as root:
            directory = Path(root)
            write_log(directory, EXPIRED, CUTOFF - 1)
            write_log(directory, RECENT, CUTOFF)
            write_log(directory, "maafw.log", CUTOFF - 1)
            write_log(directory, "maafw.bak.manual.log", CUTOFF - 1)
            write_log(directory, "service.log", CUTOFF - 1)
            child = directory / "maafw.bak.2026.11.20-20.37.54.1.log"
            child.mkdir()
            write_log(child, EXPIRED, CUTOFF - 1)

            scanning = Event()

            @contextmanager
            def scandir(path):
                scanning.set()
                try:
                    with os.scandir(path) as entries:
                        yield entries
                finally:
                    scanning.clear()

            def unlink(path):
                self.assertFalse(scanning.is_set())
                os.unlink(path)

            with patch("maa_log.time", return_value=NOW), patch("maa_log.scandir", side_effect=scandir), \
                    patch("maa_log.unlink", side_effect=unlink), self.assertLogs(maa_log.logger, level="INFO") as logs:
                maa_log.prune_archives(directory, Event())

            self.assertEqual(len(logs.output), 1)
            self.assertIn("过期 1 个，删除 1 个", logs.output[0])
            self.assertEqual({path.name for path in directory.iterdir()}, {
                RECENT, "maafw.log", "maafw.bak.manual.log", "service.log", child.name,
            })
            self.assertTrue((child / EXPIRED).is_file())

    def test_missing_log_directory_is_reported_as_empty(self):
        with TemporaryDirectory() as root, self.assertLogs(maa_log.logger, level="INFO") as logs:
            maa_log.prune_archives(Path(root) / "missing", Event())
        self.assertEqual(len(logs.output), 1)
        self.assertEqual(logs.records[0].levelname, "INFO")
        self.assertIn("无归档可清理", logs.output[0])

    def test_denied_deletions_log_once_and_other_archives_are_removed(self):
        with TemporaryDirectory() as root:
            directory = Path(root)
            locked = write_log(directory, EXPIRED, CUTOFF - 1)
            also_locked = write_log(directory, RECENT, CUTOFF - 1)
            removable = write_log(directory, "maafw.bak.2026.11.21-19.36.53.5.log", CUTOFF - 1)

            def unlink(path):
                if Path(path) in {locked, also_locked}:
                    raise PermissionError("测试文件被占用")
                os.unlink(path)

            with patch("maa_log.time", return_value=NOW), patch("maa_log.unlink", side_effect=unlink), \
                    self.assertLogs(maa_log.logger, level="WARNING") as logs:
                maa_log.prune_archives(directory, Event())

            self.assertEqual(len(logs.output), 1)
            self.assertIn("删除 1 个，已不存在 0 个，失败 2 个", logs.output[0])
            self.assertIn("PermissionError: 测试文件被占用", logs.output[0])
            self.assertTrue(locked.is_file() and also_locked.is_file())
            self.assertFalse(removable.exists())

    def test_archive_already_deleted_by_maa_does_not_warn(self):
        with TemporaryDirectory() as root:
            directory = Path(root)
            vanished = write_log(directory, EXPIRED, CUTOFF - 1)
            write_log(directory, RECENT, CUTOFF - 1)

            def unlink(path):
                os.unlink(path)
                if Path(path) == vanished:
                    raise FileNotFoundError(path)

            with patch("maa_log.time", return_value=NOW), patch("maa_log.unlink", side_effect=unlink), \
                    self.assertLogs(maa_log.logger, level="INFO") as logs:
                maa_log.prune_archives(directory, Event())
            self.assertEqual(list(directory.iterdir()), [])
            self.assertEqual(len(logs.output), 1)
            self.assertEqual(logs.records[0].levelname, "INFO")
            self.assertIn("删除 1 个，已不存在 1 个，失败 0 个", logs.output[0])

    def test_stop_ends_the_current_sweep_between_archives(self):
        with TemporaryDirectory() as root:
            directory = Path(root)
            write_log(directory, EXPIRED, CUTOFF - 1)
            write_log(directory, RECENT, CUTOFF - 1)
            stopped = Event()

            def unlink(path):
                os.unlink(path)
                stopped.set()

            with patch("maa_log.time", return_value=NOW), patch("maa_log.unlink", side_effect=unlink), \
                    self.assertLogs(maa_log.logger, level="INFO") as logs:
                maa_log.prune_archives(directory, stopped)
            self.assertEqual(len(list(directory.iterdir())), 1)
            self.assertIn("归档清理已中止", logs.output[0])

    def test_periodic_cleanup_runs_immediately_then_waits_48_hours(self):
        directory = Path("unused")
        stopped = Mock()
        stopped.is_set.return_value = False
        stopped.wait.side_effect = [False, True]
        with patch("maa_log.prune_archives") as prune:
            maa_log._prune_periodically(directory, stopped)
        self.assertEqual(stopped.wait.call_args_list, [call(48 * 60 * 60), call(48 * 60 * 60)])
        self.assertEqual(prune.call_args_list, [call(directory, stopped), call(directory, stopped)])

    def test_worker_start_failure_keeps_service_context_active(self):
        with patch("maa_log.Thread") as thread, self.assertLogs(maa_log.logger, level="WARNING") as logs:
            worker = thread.return_value
            worker.start.side_effect = RuntimeError("系统未创建归档线程")
            with maa_log.maintain_archives(Path("unused")):
                self.assertIn("归档清理线程启动失败", logs.output[0])
                self.assertIn("RuntimeError: 系统未创建归档线程", logs.output[0])
        worker.join.assert_not_called()

    def test_daemon_publishes_ready_without_waiting_for_archive_scan(self):
        with TemporaryDirectory() as root:
            runtime = Path(root)
            directory = runtime / "logs"
            directory.mkdir()
            expired = write_log(directory, EXPIRED, CUTOFF - 1)
            recent = write_log(directory, RECENT, CUTOFF + 1)
            args = Namespace(ready="ready.json", hwnd=1, method="framepool")
            server_directory = runtime / "service"
            state_file = server_directory / "server.json"
            ready_file = server_directory / args.ready
            prune = maa_log.prune_archives
            ready_published = Event()
            cleanup_finished = Event()
            observed_ready = []
            ready_results = []

            def publish_ready(path, data):
                if path == ready_file:
                    ready_results.append(data)
                    ready_published.set()

            def wait_for_ready(path, stopped):
                observed_ready.append(ready_published.wait(2))
                prune(path, stopped)
                cleanup_finished.set()

            with patch.object(service, "RUNTIME", runtime), patch.object(service, "DIRECTORY", server_directory), \
                    patch.object(service, "INFO", state_file), patch.object(service.Session, "connect"), \
                    patch.object(service, "service_lock", return_value=nullcontext()), \
                    patch.object(service, "clear_screenshots"), \
                    patch("service.ThreadingHTTPServer") as server, patch("maa_log.time", return_value=NOW), \
                    patch.object(service, "write_json", side_effect=publish_ready), \
                    patch("maa_log.prune_archives", side_effect=wait_for_ready):
                server.return_value.server_port = 1234
                server.return_value.serve_forever.side_effect = lambda **_: cleanup_finished.wait(5)
                service.serve(args)

            self.assertEqual([result["result"] for result in ready_results], ["success"])
            self.assertEqual(observed_ready, [True])
            self.assertFalse(expired.exists())
            self.assertTrue(recent.is_file())
