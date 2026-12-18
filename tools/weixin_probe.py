"""微信 iLink 通信与独立验证入口，不连接游戏。"""
import base64
import hashlib
import json
import logging
import secrets
import threading
import time
import uuid
from io import BytesIO
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import qrcode
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad
from PIL import Image, ImageDraw, ImageFont
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

API = "https://ilinkai.weixin.qq.com"
CDN = "https://novac2c.cdn.weixin.qq.com/c2c"


class NoRedirect(HTTPRedirectHandler):
    # 防：携带登录凭据的请求不跟随 HTTP 跳转。
    def redirect_request(self, *args):
        return None


def trusted(url):
    parts = urlsplit(url)
    # 防：扫码换区和上传地址来自服务响应，只向微信 HTTPS 域发送数据。
    if parts.scheme != "https" or not (parts.hostname or "").endswith(".weixin.qq.com"):
        raise ValueError("微信服务地址不符合预期")
    return url


def build_request(base, method, body=None, token=None):
    headers = {"iLink-App-Id": "bot", "iLink-App-ClientVersion": "256"}
    if token:
        headers["Authorization"] = "Bearer " + token
        body = {**body, "base_info": {"channel_version": "0.1.0", "bot_agent": "CurrencyWarsKit/0.1.0"}}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        headers["AuthorizationType"] = "ilink_bot_token"
        headers["X-WECHAT-UIN"] = base64.b64encode(str(secrets.randbits(32)).encode()).decode()
        data = json.dumps(body).encode()
    return Request(trusted(base).rstrip("/") + "/ilink/bot/" + method, data, headers)


def request(base, method, body=None, token=None, timeout=35):
    req = build_request(base, method, body, token)
    with build_opener(NoRedirect).open(req, timeout=timeout) as response:
        result = json.load(response)
    return checked(result)


def checked(result):
    # 防：HTTP 200 也可能包含业务错误，不打印微信响应原文。
    if result.get("ret") or result.get("errcode"):
        raise RuntimeError(f"接口错误 ret={result.get('ret')} errcode={result.get('errcode')}")
    return result


def test_image(code):
    image = Image.new("RGB", (640, 320), "#20242c")
    draw = ImageDraw.Draw(image)
    draw.text((42, 45), "CurrencyWarsKit", fill="#70cfaa", font=ImageFont.load_default(36))
    draw.text((42, 122), code, fill="white", font=ImageFont.load_default(74))
    draw.text((42, 245), "Python  /  WeChat image test", fill="#b6a5ff", font=ImageFont.load_default(25))
    data = BytesIO()
    image.save(data, "PNG")
    return data.getvalue()


def upload(call, user, raw):
    key = secrets.token_bytes(16)
    # iLink 媒体协议指定 AES-128-ECB、PKCS#7 和原图 MD5。
    cipher = AES.new(key, AES.MODE_ECB).encrypt(pad(raw, 16))
    filekey = secrets.token_hex(16)
    ticket = call("getuploadurl", {"filekey": filekey, "media_type": 1, "to_user_id": user,
                  "rawsize": len(raw), "rawfilemd5": hashlib.md5(raw).hexdigest(), "filesize": len(cipher),
                  "no_need_thumb": True, "aeskey": key.hex()})
    url = ticket.get("upload_full_url") or CDN + "/upload?" + urlencode({
        "encrypted_query_param": ticket["upload_param"], "filekey": filekey})
    req = Request(trusted(url), cipher, {"Content-Type": "application/octet-stream"})
    with build_opener(NoRedirect).open(req, timeout=20) as response:
        param = response.headers.get("x-encrypted-query-param") or response.headers.get("x-encrypted-param")
    # 防：缺少 CDN 返回的图片引用时无法组成有效的图片消息。
    if not param:
        raise ValueError("缺少图片引用")
    media = {"encrypt_query_param": param, "aes_key": base64.b64encode(key.hex().encode()).decode(),
             "encrypt_type": 1}
    return {"type": 2, "image_item": {"media": media, "mid_size": len(cipher), "hd_size": len(cipher)}}


def match(message, owner, code):
    return (message.get("from_user_id") == owner and message.get("message_type") == 1
            and any(item.get("type") == 1 and item["text_item"]["text"].strip() == code
                    for item in message.get("item_list", [])))


class Link(QObject):
    display = Signal(bytes, str)

    def __init__(self):
        super().__init__()
        self.cancelled = threading.Event()

    def show(self, message, qr=b""):
        self.display.emit(qr, message)

    def remaining(self, deadline):
        if self.cancelled.is_set():
            raise InterruptedError
        return time.monotonic() < deadline

    def login(self):
        self.stage = "获取二维码"
        start = request(API, "get_bot_qrcode?bot_type=3", {"local_token_list": []})
        png = BytesIO()
        qrcode.make(start["qrcode_img_content"], box_size=6).save(png, format="PNG")
        self.show("请用本人微信扫码。确认换绑将替换原 ClawBot。", png.getvalue())
        self.stage = "等待扫码"
        base = API
        deadline = time.monotonic() + 300
        while self.remaining(deadline):
            try:
                result = request(base, "get_qrcode_status?" + urlencode({"qrcode": start["qrcode"]}),
                                 timeout=min(35, max(1, deadline - time.monotonic())))
            except TimeoutError:
                continue
            status = result["status"]
            if result.get("need_verifycode"):
                raise RuntimeError("本次登录需要手机 PIN，当前验证窗口不支持")
            if status == "confirmed":
                return result
            if status == "expired":
                break
            if status == "scaned_but_redirect":
                host = result["redirect_host"]
                base = trusted(host if "://" in host else "https://" + host)
            if status == "scaned":
                self.show("已扫码，请在手机上确认本人绑定。")
            time.sleep(1)
        raise TimeoutError

    def bind(self):
        account = self.login()
        self.stage = "核对绑定身份"
        user, token = account["ilink_user_id"], account["bot_token"]
        # 防：缺少本人身份时不允许其他聊天对象触发测试。
        if not user or not token:
            raise ValueError("绑定信息不完整")
        return dict(user=user, token=token, base=trusted(account.get("baseurl") or API), cursor="")

    def verify(self, account):
        self.stage = "接收会话口令"
        code = str(secrets.randbelow(900000) + 100000)
        self.show(f"请在微信 ClawBot 对话中发送 {code}，限时 5 分钟。")
        deadline = time.monotonic() + 300
        cursor = account["cursor"]
        while self.remaining(deadline):
            try:
                data = request(account["base"], "getupdates", {"get_updates_buf": cursor}, account["token"],
                               min(45, max(1, deadline - time.monotonic())))
            except TimeoutError:
                continue
            cursor = data.get("get_updates_buf", cursor)
            for msg in data.get("msgs", []):
                if match(msg, account["user"], code):
                    # 防：缺失会话令牌时不能把本次验证码当成可回复的会话。
                    if not msg.get("context_token"):
                        raise ValueError("缺少会话令牌")
                    return {**account, "context": msg["context_token"], "cursor": cursor}, code
        raise TimeoutError

    def deliver(self, account, text, image=None):
        def call(method, body):
            return request(account["base"], method, body, account["token"])

        def send(item):
            call("sendmessage", {"msg": {"from_user_id": "", "to_user_id": account["user"],
                 "client_id": str(uuid.uuid4()), "message_type": 2, "message_state": 2,
                 "context_token": account["context"], "item_list": [item]}})

        self.stage = "发送文字"
        send({"type": 1, "text_item": {"text": text}})
        if image is not None:
            self.stage = "上传图片（文字已提交）"
            item = upload(call, account["user"], image)
            self.stage = "发送图片（文字已提交）"
            send(item)


def failure(stage, error):
    detail = type(error).__name__
    if isinstance(error, HTTPError):
        detail += f" HTTP {error.code}"
    elif isinstance(error, RuntimeError):
        detail += " " + str(error)
    return f"微信{stage}失败：{detail}"


class Probe(Link):
    def run(self):
        try:
            account, code = self.verify(self.bind())
            self.deliver(account, f"CurrencyWarsKit · 已收到测试口令 {code}。", test_image(code))
            self.show("微信接口已接受文字和图片。请核对手机，验证已停止，可关闭窗口。")
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
            message = failure(self.stage, error)
            logging.error(message)
            self.show(message + "。已停止，请关闭窗口。")


def main():
    app = QApplication([])
    window = QWidget()
    window.setWindowTitle("CurrencyWarsKit · 微信通信验证")
    layout = QVBoxLayout(window)
    qr, status = QLabel(), QLabel("正在请求微信绑定二维码…")
    for label in (qr, status):
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(label)
    status.setFixedWidth(420)
    status.setWordWrap(True)
    window.setStyleSheet("background:#20242c;color:white;font: 16px 'Microsoft YaHei';padding:8px")

    def display(data, text):
        pixmap = QPixmap()
        if data:
            pixmap.loadFromData(data)
        qr.setPixmap(pixmap)
        status.setText(text)
        window.adjustSize()

    probe = Probe()
    probe.display.connect(display, Qt.ConnectionType.QueuedConnection)
    window.show()
    threading.Thread(target=probe.run, daemon=True).start()
    app.exec()


if __name__ == "__main__":
    main()
