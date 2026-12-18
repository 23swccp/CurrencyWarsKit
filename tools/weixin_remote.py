"""本人微信私聊指令，长轮询和桌面动作共用 Qt 主线程。"""
import json
import logging
import re
import time

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from flow import opening_stats
from flow.opening_rules import read_json, validate
from mail_notify import receipt_image
from weixin_probe import build_request, checked, failure

logger = logging.getLogger("cw.gui.weixin")
HELP = ("帮助 · 状态 · 统计 · 截图\n方案 → 查看编号\n运行 1 → 执行已保存的方案 1\n停止 → 中断本窗口的刷取")


def milliseconds():
    return time.time_ns() // 1_000_000


class Listener(QObject):
    command = Signal(str, object)
    stopped = Signal(str)
    disabled = Signal()

    def __init__(self, dialog):
        super().__init__(dialog)
        self.dialog = dialog
        self.network = QNetworkAccessManager(self)
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.poll)
        self.reply = None
        self.active = False

    def start(self):
        self.since = milliseconds()
        self.seen = {}
        self.active = True
        self.poll()

    def stop(self):
        self.active = False
        self.timer.stop()
        self.disabled.emit()
        if self.reply is not None:
            pending, self.reply = self.reply, None
            pending.abort()

    def poll(self):
        account = self.dialog.account
        req = build_request(account["base"], "getupdates", {"get_updates_buf": account["cursor"]}, account["token"])
        query = QNetworkRequest(QUrl(req.full_url))
        query.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                           QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        query.setTransferTimeout(45000)
        for key, value in req.header_items():
            query.setRawHeader(key.encode(), value.encode())
        self.reply = self.network.post(query, req.data)
        self.reply.finished.connect(self.received)

    def received(self):
        reply = self.sender()
        reply.deleteLater()
        # 防：关闭后旧请求的回调不能执行指令，也不能重新开启监听。
        if reply is not self.reply:
            return
        self.reply = None
        if reply.error() == QNetworkReply.NetworkError.TimeoutError:
            self.timer.start(500)
            return
        try:
            if reply.error() != QNetworkReply.NetworkError.NoError:
                raise RuntimeError(reply.error().name)
            if reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) != 200:
                raise RuntimeError("非预期 HTTP 响应")
            data = checked(json.loads(bytes(reply.readAll())))
            self.consume(data)
        except (ValueError, KeyError, TypeError, AttributeError, RuntimeError) as error:
            self.stop()
            self.stopped.emit(failure("远控监听", error))
            return
        if self.active:
            self.timer.start(300)

    def consume(self, data):
        account = self.dialog.account
        now = milliseconds()
        cutoff = max(self.since, now - 90000)
        self.seen = {key: stamp for key, stamp in self.seen.items() if stamp >= cutoff}
        cursor = data.get("get_updates_buf") or account["cursor"]
        context = account["context"]
        commands = []
        for msg in data.get("msgs", []):
            # 防：群聊、机器人回声及非绑定用户不能授权游戏操作。
            if (msg.get("from_user_id") != account["user"] or msg.get("group_id")
                    or msg.get("message_type") != 1 or msg.get("delete_time_ms")):
                continue
            key = msg.get("message_id") or msg.get("client_id")
            stamp = msg.get("create_time_ms")
            items = msg.get("item_list", [])
            # 防：微信会补发离线消息，重复与过期指令不能作用于新对局。
            if (not key or key in self.seen or type(stamp) is not int
                    or not msg.get("context_token") or len(items) != 1 or items[0].get("type") != 1):
                continue
            # 防：实测本机慢约 860 毫秒，长轮询立即返回时微信时间会领先。
            if not cutoff <= stamp <= now + 3000:
                logger.warning("微信远控忽略消息：时间超出监听范围，本机减消息时间=%dms", now - stamp)
                continue
            self.seen[key] = stamp
            context = msg["context_token"]
            commands.append((items[0]["text_item"]["text"].strip(), stamp))
        if cursor != account["cursor"] or commands:
            if not self.dialog.save({**account, "cursor": cursor, "context": context}):
                raise RuntimeError("保存消息进度失败")
        for text, stamp in commands:
            if self.active:
                logger.info("微信远控收到本人私聊，本机减消息时间=%dms", now - stamp)
                self.command.emit(text, stamp)


def screenshot():
    import service
    state = service.status()
    if not state.get("connected"):
        return "游戏服务尚未连接。请先启动方案或在电脑上连接游戏。", None
    if state["operation"] == "opening-run":
        path = state.get("opening_screenshot")
        if not path:
            return "本次刷取还没有保存画面，请稍后再试。", None
        label = "刷取中 · 本次任务最近保存的游戏画面（非实时）"
    else:
        result = service.request("screenshot")
        if result["result"] != "success":
            return "截图未完成：" + result["message"], None
        path = result["screenshot"]
        label = "当前游戏画面"
    return receipt_image(label, path, "微信远程截图")


class Commands:
    def __init__(self, window):
        self.window = window
        self.listed = []
        self.stats = ""
        self.started = 0
        self.from_chat = self.stopping = False

    def owns(self, action):
        return self.stopping if action == "stop" else self.from_chat and action in {"connect-game", "opening-run"}

    def reset(self):
        self.listed.clear()
        if self.from_chat and self.window.pending_game_action:
            self.window.pending_game_action = None
            self.window.release_controls("opening-run")
        self.from_chat = self.stopping = False

    def outcome(self, title, message):
        # 结果通知已开启时，由通知渠道统一发送，避免重复。
        if self.from_chat and not self.window.weixin.account["enabled"]:
            self.window.weixin.start("回复", f"{title} · {message}")
        self.from_chat = False

    def stop_result(self, message):
        if self.stopping:
            self.window.weixin.start("回复", message)
            self.stopping = False

    def files(self):
        folder = self.window.opening_editor.plan_dir
        return sorted(p for p in folder.iterdir() if p.suffix.lower() == ".json" and p.is_file()
                      and p.resolve().parent == folder.resolve())

    def handle(self, text, stamp):
        window = self.window
        if text == "截图":
            window.weixin.start("远程截图")
            return
        try:
            message = self.answer(text, stamp)
        except (OSError, ValueError) as error:
            logger.warning("微信方案操作失败：%s: %s", type(error).__name__, error)
            message = "方案读取或校验失败，请检查本地方案后重新发送「方案」。"
        window.weixin.start("回复", message)

    def answer(self, text, stamp):
        window = self.window
        processes = window.processes
        connecting = window.pending_game_action and window.pending_game_action[0] == "opening-run"
        running = "opening-run" in processes
        if text == "状态":
            if "stop" in processes:
                return "正在停止刷取"
            if running or connecting:
                names = " → ".join(p.stem if p else window.run_name for p in window.run_paths)
                return ("刷取中" if running else "正在连接游戏") + " · " + names
            return "当前窗口没有刷取任务 · " + window.status.text()
        if text == "统计":
            if self.stats:
                return self.stats
            if running or connecting:
                return "本次还没有已完成的局次。"
            stats = window.opening_editor.current_stats()
            return opening_stats.summary(stats) if stats else "暂无刷取统计。"
        if text == "方案":
            files = self.files()
            self.listed = [(p, p.stat().st_mtime_ns) for p in files]
            return "\n".join(f"{i}. {p.stem}" for i, p in enumerate(files, 1)) or "本地方案库为空。"
        if text == "停止":
            if "stop" in processes:
                return "正在停止，请等待完成。"
            if not (running or connecting) or stamp < self.started:
                return "没有可停止的对应任务。"
            if connecting:
                self.from_chat = False
                window.pending_game_action = None
                window.release_controls("opening-run")
                return "已取消待启动的刷取，连接完成后不会执行方案。"
            self.stopping = True
            window.run_cli("stop", ["stop"])
            return "已请求停止当前刷取。"
        match = re.fullmatch(r"运行\s*([1-9][0-9]{0,5})", text)
        if not match:
            return HELP
        if processes:
            return "当前正在执行操作，请稍后再试。"
        number = int(match[1])
        if number > len(self.listed):
            return "请先发送「方案」并使用列表中的编号。"
        path, modified = self.listed[number - 1]
        if self.files() != [p for p, _ in self.listed] or path.stat().st_mtime_ns != modified:
            return "方案已变化，请重新发送「方案」。"
        plan = read_json(path)
        try:
            validate(plan, window.opening_editor.icons)
        except ValueError as error:
            # 防：画布允许保存未连完的方案，远端需要知道哪个节点阻止了启动。
            logger.warning("微信运行方案「%s」校验失败：ValueError: %s", path.stem, error)
            return f"「{path.stem}」未启动：{error}。请在电脑上修改并保存，再发送「方案」。"
        try:
            window.snapshot(plan)
        except OSError:
            window.release_controls("opening-run")
            raise
        self.from_chat = True
        window.run_paths = [path]
        window.run_cli("opening-run", ["opening-run", str(window.opening_plan_path)])
        return f"已请求运行「{path.stem}」，正在连接游戏。"
