import unittest
from unittest.mock import Mock, call

from flow.auto_shop import run


def board():
    return {"result": "success", "screen": "备战", "shop": "closed", "slots": {"bench_1": None}}


def market(name=None, mode="free"):
    return {"result": "success", "screen": "备战", "shop": "open", "shop_slots": {"shop_1": name},
            "shop_goods": {}, "shop_prices": {"shop_1": 2}, "refresh_mode": mode, "gold": 5, "refresh_cost": 2}


def plan():
    return {"character": "白露", "quantity": 1, "refresh_limit": 2,
            "bought": 0, "refreshed": 0, "purchases": []}


class AutoShopTests(unittest.TestCase):
    def test_refreshes_then_buys_user_target_and_stops(self):
        session = Mock(stopping=False)
        session.observe.side_effect = [board(), board()]
        session.shop.side_effect = [market(), board()]
        session.refresh_shop.return_value = market("白露", "paid")
        session.buy_character.return_value = {"result": "success", "evidence": {"gold_before": 5}}
        state = plan()
        self.assertEqual(run(session, state)["result"], "success")
        self.assertEqual((state["bought"], state["refreshed"]), (1, 1))
        session.refresh_shop.assert_called_once_with(expected_mode="free")
        session.buy_character.assert_called_once_with("shop_1", "白露")
        self.assertEqual(state["purchases"][0]["name"], "白露")

    def test_limit_shared_across_stages_and_paid_refresh(self):
        session = Mock(stopping=False)
        session.observe.return_value = board()
        session.shop.side_effect = [market(mode="paid"), board()]
        session.refresh_shop.return_value = market(mode="paid")
        state = plan(); state["refreshed"] = 1
        self.assertEqual(run(session, state)["result"], "success")
        self.assertEqual(state["refreshed"], 2)
        session.refresh_shop.assert_called_once_with(expected_mode="paid")
        session.buy_character.assert_not_called()

    def test_no_target_or_already_satisfied_does_not_open_shop(self):
        session = Mock(stopping=False); session.observe.return_value = board()
        state = plan(); state["bought"] = 1
        run(session, None); run(session, state)
        session.shop.assert_not_called()

    def test_failed_purchase_does_not_count_or_retry(self):
        session = Mock(stopping=False); session.observe.return_value = board()
        session.shop.return_value = market("白露")
        session.buy_character.return_value = {"result": "uncertain", "message": "购买待确认"}
        state = plan()
        self.assertEqual(run(session, state)["result"], "uncertain")
        self.assertEqual(state["bought"], 0)
        session.buy_character.assert_called_once()
        session.refresh_shop.assert_not_called()

    def test_unknown_shop_item_stops_before_refresh(self):
        session = Mock(stopping=False); session.observe.return_value = board()
        page = market(); page["shop_goods"] = {"shop_1": {"kind": "unknown"}}
        session.shop.return_value = page
        self.assertEqual(run(session, plan())["result"], "uncertain")
        session.refresh_shop.assert_not_called()

    def test_buy_two_copies_from_distinct_slots(self):
        session = Mock(stopping=False)
        session.observe.side_effect = [board(), board(), board()]
        second = market(); second["shop_slots"] = {"shop_2": "白露"}
        second["shop_prices"] = {"shop_2": 2}
        session.shop.side_effect = [market("白露"), board(), second, board()]
        session.buy_character.return_value = {"result": "success", "evidence": {}}
        state = plan(); state["quantity"] = 2
        self.assertEqual(run(session, state)["result"], "success")
        self.assertEqual(state["bought"], 2)
        self.assertEqual(session.buy_character.call_args_list, [call("shop_1", "白露"), call("shop_2", "白露")])

    def test_full_bench_returns_board_for_lineup(self):
        session = Mock(stopping=False); full = board(); full["slots"]["bench_1"] = {"name": "白露"}
        session.observe.return_value = full
        result = run(session, plan())
        self.assertEqual((result["result"], result["message"]), ("success", "备战席已满"))
        session.shop.assert_not_called()

    def test_observation_failure_preserves_reason(self):
        session = Mock(stopping=False)
        session.observe.return_value = {"result": "failed", "message": "截图失败"}
        result = run(session, plan())
        self.assertEqual((result["result"], result["message"]), ("failed", "截图失败"))
        session.shop.assert_not_called()

    def test_zero_refresh_limit_only_checks_current_goods(self):
        session = Mock(stopping=False); session.observe.return_value = board()
        session.shop.side_effect = [market(), board()]
        state = plan(); state["refresh_limit"] = 0
        self.assertEqual(run(session, state)["result"], "success")
        session.refresh_shop.assert_not_called()

    def test_insufficient_gold_closes_shop_to_continue(self):
        for page in (market(mode="paid"), market("白露")):
            with self.subTest(page=page):
                session = Mock(stopping=False)
                session.observe.return_value = board()
                page["gold"] = 1
                session.shop.side_effect = [page, board()]
                state = plan()
                self.assertEqual(run(session, state)["result"], "success")
                self.assertEqual(state["refreshed"], 0)
                session.refresh_shop.assert_not_called()
                session.buy_character.assert_not_called()

    def test_stop_during_purchase_does_not_send_more_input(self):
        session = Mock(stopping=False); session.observe.return_value = board()
        session.shop.return_value = market("白露")
        def buy(*args):
            session.stopping = True
            return {"result": "success", "evidence": {}}
        session.buy_character.side_effect = buy
        state = plan()
        self.assertEqual(run(session, state)["result"], "failed")
        self.assertEqual(state["bought"], 1)
        self.assertEqual(session.shop.call_args_list, [call("open")])
