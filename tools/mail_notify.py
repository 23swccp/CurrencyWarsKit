"""刷取邮件的本机凭据、回执附件与后台投递。"""
import base64
import ctypes
from dataclasses import asdict, dataclass, field
from email.headerregistry import Address
from email.errors import MessageError
from email.message import EmailMessage
import json
import logging
from pathlib import Path
import smtplib
import ssl

from PySide6.QtCore import QObject, QRunnable, Signal

logger = logging.getLogger("cw.gui")
SCREENSHOTS = Path(__file__).resolve().parent / ".runtime/screenshots"


class Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def protect(data, *, decrypt=False):
    source = ctypes.create_string_buffer(data)
    raw = Blob(len(data), ctypes.addressof(source))
    output = Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    # CRYPTPROTECT_UI_FORBIDDEN，使用当前 Windows 用户范围。
    if not function(ctypes.byref(raw), None, None, None, None, 1, ctypes.byref(output)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(output.data))


@dataclass(frozen=True)
class Account:
    host: str
    port: int
    starttls: bool
    user: str
    password: str = field(repr=False)
    recipient: str = ""

    def validate(self):
        # 防：设置来自用户输入，邮件仅支持一个发件人和一个收件人。
        if not self.host or any(c.isspace() or c in "/@" for c in self.host):
            raise ValueError("请填写 SMTP 服务器地址，例如 smtp.qq.com")
        if not self.password:
            raise ValueError("请填写邮箱授权码")
        for label, value in (("登录邮箱", self.user), ("收件邮箱", self.recipient or self.user)):
            try:
                address = Address(addr_spec=value)
                if not address.username or not address.domain or not value.isascii():
                    raise ValueError
            except (ValueError, MessageError, IndexError) as error:
                raise ValueError(f"{label}需要一个完整的英文邮箱地址") from error

    def encrypted(self):
        return base64.b64encode(protect(json.dumps(asdict(self)).encode())).decode("ascii")

    @classmethod
    def read(cls, settings):
        encoded = settings.value("smtp/account", "")
        if not encoded:
            return None
        return cls(**json.loads(protect(base64.b64decode(encoded, validate=True), decrypt=True)))


def receipt_image(content, screenshot, channel):
    image = None
    if screenshot is not None:
        # 防：无图回执及已清理的截图不能替换为其他局的文件。
        try:
            path = Path(screenshot).resolve()
            if path.parent != SCREENSHOTS or path.suffix != ".png" or not path.stem.isdecimal():
                raise ValueError("无有效回执截图")
            image = path.read_bytes()
        except (OSError, ValueError) as error:
            logger.warning("%s 附件未提供或不可读：%s", channel, type(error).__name__)
            content += "\n\n本次回执没有可用的游戏截图。"
    return content, image


def compose(account, title, content, screenshot):
    message = EmailMessage()
    message["Subject"] = f"CurrencyWarsKit · {title}"
    message["From"] = account.user
    message["To"] = account.recipient or account.user
    content, image = receipt_image(content, screenshot, "SMTP")
    message.set_content(content)
    if image is not None:
        message.add_attachment(image, maintype="image", subtype="png", filename="opening.png")
    return message


class DeliverySignals(QObject):
    finished = Signal(bool, str)


class Delivery(QRunnable):
    def __init__(self, account, message):
        super().__init__()
        self.account = account
        self.message = message
        self.signals = DeliverySignals()

    def run(self):
        account = self.account
        stage = "连接服务器"
        # 防：网络异常及服务器拒绝只影响邮件，服务器原文可能包含登录信息。
        try:
            context = ssl.create_default_context()
            if account.starttls:
                smtp = smtplib.SMTP(account.host, account.port, timeout=15)
            else:
                smtp = smtplib.SMTP_SSL(account.host, account.port, timeout=15, context=context)
            with smtp:
                if account.starttls:
                    stage = "建立 STARTTLS 加密连接"
                    smtp.starttls(context=context)
                stage = "登录邮箱"
                smtp.login(account.user, account.password)
                stage = "提交邮件"
                smtp.send_message(self.message)
                stage = "关闭连接（邮件已提交）"
        except (OSError, ValueError, smtplib.SMTPException) as error:
            code = f" · {error.smtp_code}" if isinstance(error, smtplib.SMTPResponseException) else ""
            text = f"SMTP {stage}失败 · {type(error).__name__}{code}"
            logger.warning(text)
            self.signals.finished.emit(False, text)
        else:
            self.signals.finished.emit(True, "SMTP 服务器已接受邮件，请查收。")
