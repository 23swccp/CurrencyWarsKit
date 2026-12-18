"""独立验证程序的离线测试，不使用本人凭据。"""
import base64
from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch


class ProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import weixin_probe
        except ModuleNotFoundError as error:
            if error.name in {"Crypto", "qrcode"}:
                raise unittest.SkipTest("需安装微信验证可选依赖") from error
            raise
        cls.wx = weixin_probe

    def test_only_owner_text(self):
        msg = dict(from_user_id="owner", message_type=1, item_list=[dict(type=1, text_item=dict(text="123456"))])
        self.assertTrue(self.wx.match(msg, "owner", "123456"))
        self.assertFalse(self.wx.match(msg, "other", "123456"))
        self.assertFalse(self.wx.match(msg, "owner", "654321"))
        self.assertFalse(self.wx.match(dict(msg, message_type=2), "owner", "123456"))

    def test_reply_after_cursor_once(self):
        probe = self.wx.Probe()
        account = dict(ilink_user_id="owner", bot_token="secret")
        msg = dict(from_user_id="owner", message_type=1, context_token="test-context",
                   item_list=[dict(type=1, text_item=dict(text="100000"))])
        responses = [dict(get_updates_buf="cursor"), dict(msgs=[msg, msg]), {}, {}]
        with patch.object(probe, "login", return_value=account), patch.object(probe, "show"), \
                patch.object(self.wx.secrets, "randbelow", return_value=0), \
                patch.object(self.wx, "request", side_effect=responses) as api, \
                patch.object(self.wx, "upload", return_value=dict(type=2)):
            probe.run()
        self.assertEqual([c.args[1] for c in api.call_args_list],
                         ["getupdates", "getupdates", "sendmessage", "sendmessage"])
        self.assertEqual(api.call_args_list[1].args[2]["get_updates_buf"], "cursor")
        for call in api.call_args_list[2:]:
            self.assertEqual(call.args[2]["msg"]["context_token"], "test-context")
            self.assertEqual(call.args[2]["msg"]["to_user_id"], "owner")

    def test_upload_generated_image(self):
        from Crypto.Util.Padding import unpad
        call = Mock(return_value={"upload_param": "test"})
        raw = self.wx.test_image("987654")
        with patch.object(self.wx, "build_opener") as opener:
            cdn = opener.return_value.open
            cdn.return_value.__enter__.return_value.headers = {"x-encrypted-query-param": "result"}
            image = self.wx.upload(call, "owner", raw)["image_item"]
        key = bytes.fromhex(base64.b64decode(image["media"]["aes_key"]).decode())
        cipher = self.wx.AES.new(key, self.wx.AES.MODE_ECB)
        req = cdn.call_args.args[0]
        self.assertEqual(unpad(cipher.decrypt(req.data), 16), raw)
        self.assertNotIn("Authorization", req.headers)
        self.assertEqual(image["media"]["encrypt_query_param"], "result")
        self.assertEqual(image["mid_size"], len(req.data))

    def test_foreign_host_rejected(self):
        for url in ("http://ilinkai.weixin.qq.com", "https://ilinkai.weixin.qq.com.example.com"):
            with self.assertRaises(ValueError):
                self.wx.trusted(url)

    def test_error_redacted(self):
        with patch.object(self.wx, "build_opener") as opener, patch.object(self.wx.Probe, "show"), \
                self.assertLogs(level="ERROR") as logs:
            opener.return_value.open.return_value.__enter__.return_value = BytesIO(
                json.dumps({"ret": -2, "errmsg": "sensitive"}).encode())
            self.wx.Probe().run()
        self.assertIn("获取二维码", logs.output[0])
        self.assertIn("ret=-2", logs.output[0])
        self.assertNotIn("sensitive", logs.output[0])
