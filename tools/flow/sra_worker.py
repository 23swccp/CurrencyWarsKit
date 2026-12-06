"""运行于 SRA 的 Python 环境，标准输出专供父进程读取。"""
import json
import os
from pathlib import Path
import sys


class Restart(Exception):
    """已确认本局不符合条件。"""


def run(options, exchange):
    sys.path.insert(0, str(Path.cwd()))
    from SRACore.util.const import VERSION
    if VERSION != "2.28.0-beta.5":
        raise RuntimeError(f"SRA 适配版本为 2.28.0-beta.5，当前为 {VERSION}")
    from SRACore.operators.factory import OperatorFactory
    from tasks.currency_wars.CurrencyWars import CurrencyWars, CurrencyWarsPage
    from tasks.currency_wars.RerollStart import RerollStart
    from tasks.currency_wars.characters import Characters

    operator = OperatorFactory.get_operator()
    # 防：两个程序各自定位窗口，观察与输入必须指向同一 HWND。
    if operator.hwnd != options["hwnd"]:
        raise RuntimeError("SRA 与 CLI 连接的游戏窗口不同")
    Characters.set_username(options["username"])

    class TargetRun(RerollStart):
        handle_invest_strategy = CurrencyWars.handle_invest_strategy

        def _enter_continue_game(self, button):
            raise RuntimeError("已有未完成对局，停止刷开局")

        def handle_boss_info(self):
            super().handle_boss_info()
            self.boss_checked = True

        def handle_game_entered(self):
            # 防：跳过首领页时没有证据确认本局符合词条条件。
            if options["affix"] and not self.boss_checked:
                raise RuntimeError("本局未确认首领词条")
            if self.reroll or (self.wanted_invest_env and not self.invest_env_satisfied):
                exchange("restart", "开局词条或投资环境未命中")
                raise Restart
            return CurrencyWars.handle_game_entered(self)

        def handle_game_initialized(self):
            self.inspect_node()
            return CurrencyWars.handle_game_initialized(self)

        def inspect_node(self):
            if exchange("checkpoint") == "restart":
                raise Restart("目标节点血量不足")

        def handle_stage_transitioned(self):
            if not self.is_game_over:
                self.inspect_node()
            return CurrencyWars.handle_stage_transitioned(self)

        def read_opening(self, operation, expected_cards=None):
            original = operator.ocr
            def read(**kwargs):
                rows = original(**kwargs)
                # 防：上游把空 OCR 当作未命中，并按识别行号点击环境卡。
                if not rows or any(not str(row[1]).strip() for row in rows):
                    raise RuntimeError("开局词条 OCR 为空")
                if expected_cards and len(rows) != expected_cards:
                    raise RuntimeError("投资环境卡片文字未读全")
                return rows
            operator.ocr = read
            try:
                return operation()
            finally:
                operator.ocr = original

        def _detect_boss_affix(self):
            return self.read_opening(super()._detect_boss_affix)

        def _detect_invest_env(self):
            return self.read_opening(super()._detect_invest_env, 3)

    for attempt in range(1, options["attempts"] + 1):
        exchange.attempt = attempt
        task = TargetRun(operator, 1)
        task.boss_checked = False
        task.set_difficulty(2)
        task.load_strategy(options["strategy"])
        task.set_boss_affix(options["affix"])
        task.set_invest_env(options["environment"])
        if task.page_locate() != CurrencyWarsPage.START:
            raise RuntimeError("请从货币战争首页开始，本轮未确认首页")
        try:
            if not task.start_game():
                raise RuntimeError("SRA 未完成开局")
            task.game_loop()
            raise RuntimeError("SRA 对局流程结束，尚未确认目标节点")
        except Restart as reason:
            if not task.abort_and_return():
                raise RuntimeError("SRA 未能确认放弃对局") from reason


if __name__ == "__main__":
    # 防：上游 OCR 原生库可能向标准输出写入初始化日志。
    channel = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr

    def exchange(kind, message=""):
        print(json.dumps({"kind": kind, "message": message, "attempt": exchange.attempt}),
              file=channel, flush=True)
        return json.loads(input())

    exchange.attempt = 0
    try:
        run(json.loads(input()), exchange)
    except Exception as error:
        exchange("uncertain", f"SRA 刷局中断：{type(error).__name__}: {error}")
