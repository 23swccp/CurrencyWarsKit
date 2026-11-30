"""在服务边界记录诊断事件，并由独立线程写入日志。"""

from contextlib import contextmanager
from copy import copy
import logging
from logging.handlers import QueueHandler, QueueListener
from queue import SimpleQueue


logger = logging.getLogger("cw")
logger.addHandler(logging.NullHandler())
logger.propagate = False
QUIET_SUCCESS = {"observe", "screenshot", "resync", "overlay"}


class _LocalQueueHandler(QueueHandler):
    def prepare(self, record):
        # 队列只跨本进程的线程，可保留异常信息给日志线程格式化。
        return copy(record)


class _LineFormatter(logging.Formatter):
    def format(self, record):
        message = super().format(record)
        return message.replace("\r\n", "\n").replace("\r", r"\r").replace("\n", r"\n")


@contextmanager
def write_to(stream):
    queue = SimpleQueue()
    handler = _LocalQueueHandler(queue)
    output = logging.StreamHandler(stream)
    output.setFormatter(_LineFormatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    listener = QueueListener(queue, output)
    previous_level = logger.level
    listener.start()
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    try:
        yield
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)
        listener.stop()


def event(name, *, level=logging.INFO, error=None, **fields):
    if error is not None:
        fields.update(error_type=type(error).__name__, error=str(error))
        if getattr(error, "winerror", None) is not None:
            fields["winerror"] = error.winerror
    message = " ".join(f"{key}={value!r}" for key, value in fields.items())
    logger.log(level, "event=%s %s", name, message, exc_info=error if level == logging.ERROR else None)


def operation(name, result, *, hwnd, source="foreground", error=None):
    outcome = result.get("result", "success")
    if outcome == "busy" or (outcome == "success" and name in QUIET_SUCCESS):
        return
    if outcome == "failed" and error is not None and name != "overlay":
        level = logging.ERROR
    elif outcome in {"failed", "uncertain"}:
        level = logging.WARNING
    else:
        level = logging.INFO
    details = {key: result[key] for key in ("screen", "reason", "message", "screenshot") if key in result}
    event("operation", level=level, error=error, operation=name, source=source, hwnd=hwnd, result=outcome, **details)
