import unittest
from unittest.mock import Mock, call, patch

from flow.auto_shop import refresh_gap, refresh_usable, run


def board():
    return {"result": "success", "screen": "备战", "shop": "closed", "slots": {"bench_1": None}}


def market(name=None, mode="free"):
    return {"result": "success", "screen": "备战", "shop": "open", "shop_slots": {"shop_1": name},
            "shop_goods": {}, "shop_prices": {"shop_1": 2}, "refresh_mode": mode, "gold": 5,
            "refresh_cost": 2, "free_refreshes": 2}


def plan():
    return {"character": "白露", "quantity": 1, "refresh_limit": 2,
            "bought": 0, "refreshed": 0, "purchases": []}


class AutoShopTests(unittest.TestCase):
    def test_buy_after_late_trail_shop(self):
        session = Mock(stopping=False)
        session.observe.side_effect = [dict(result="success", screen="开拓商店"), board(), board()]
        session.shop.side_effect = [market("白露"), board()]
        session.buy_character.return_value = dict(result="success", evidence={})
        state = plan()
        with patch("flow.auto_shop.TrailShop") as panel:
            panel.return_value.run.return_value = board()
            self.assertEqual(run(session, state)["result"], "success")
        panel.return_value.run.assert_called_once_with("close")
        session.buy_character.assert_called_once_with("shop_1", "白露")
        self.assertEqual(state["bought"], 1)

    def test_auto_opened_shelf_checked_even_at_refresh_limit(self):
        session = Mock(stopping=False)
        session.observe.side_effect = [market(), board(), board()]
        session.shop.side_effect = [board(), market("白露"), board()]
        session.buy_character.return_value = {"result": "success", "evidence": {}}
        state = dict(plan(), refreshed=2)
        self.assertEqual(run(session, state)["result"], "success")
        self.assertEqual(session.shop.call_args_list, [call("closed"), call("open"), call("closed")])
        self.assertEqual(state["bought"], 1)
        session.refresh_shop.assert_not_called()

    def test_close_failure_preserves_details(self):
        session = Mock(stopping=False)
        session.observe.return_value = market()
        session.shop.return_value = {"result": "uncertain", "message": "收起待确认"}
        self.assertEqual(run(session, plan()), session.shop.return_value)
        session.shop.assert_called_once_with("closed")
        session.observe.assert_called_once()

    def test_shop_still_open_stops_after_one_close(self):
        session = Mock(stopping=False)
        session.observe.return_value = market()
        session.shop.return_value = board()
        self.assertEqual(run(session, plan())["result"], "uncertain")
        session.shop.assert_called_once_with("closed")
        session.buy_character.assert_not_called()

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

    def test_missing_price_still_attempts_purchase(self):
        session = Mock(stopping=False)
        session.observe.side_effect = [board(), board()]
        page = market("白露"); page["shop_prices"] = {"shop_1": None}
        session.shop.side_effect = [page, board()]
        session.buy_character.return_value = {"result": "success", "evidence": {"price": 3}}
        state = plan()
        self.assertEqual(run(session, state)["result"], "success")
        session.buy_character.assert_called_once_with("shop_1", "白露")
        self.assertEqual(state["bought"], 1)

    def test_unaffordable_purchase_continues_to_node_check(self):
        session = Mock(stopping=False)
        session.observe.return_value = board()
        page = market("白露"); page["shop_prices"] = {"shop_1": None}
        session.shop.side_effect = [page, board()]
        session.buy_character.return_value = {"result": "failed", "reason": "insufficient_gold", "message": "金币不足"}
        state = plan()
        self.assertEqual(run(session, state)["result"], "success")
        self.assertEqual(state["bought"], 0)
        self.assertEqual(state["unaffordable"], 1)
        self.assertNotIn("degraded", state)

    def test_unreadable_purchase_disables_further_attempts_this_run(self):
        session = Mock(stopping=False)
        session.observe.side_effect = [board(), board()]
        page = market("白露"); page["shop_prices"] = {"shop_1": None}
        session.shop.side_effect = [page, board(), page, board()]
        session.buy_character.return_value = {"result": "uncertain", "reason": "readings_unknown", "message": "售价与金币均待确认"}
        state = plan()
        self.assertEqual(run(session, state)["result"], "success")
        self.assertEqual(run(session, state)["result"], "success")
        session.buy_character.assert_called_once()
        self.assertEqual(len(state["degraded"]), 1)

    def test_unreadable_refresh_re_reads_one_frame(self):
        session = Mock(stopping=False)
        session.observe.side_effect = [board(), board()]
        blank = market(); blank["refresh_mode"] = "unknown"; blank["refresh_cost"] = None; blank["free_refreshes"] = None
        session.shop.side_effect = [blank, market(), board()]
        session.refresh_shop.return_value = market("白露")
        session.buy_character.return_value = {"result": "success", "evidence": {}}
        state = plan()
        self.assertEqual(run(session, state)["result"], "success")
        self.assertEqual(state["refreshed"], 1)
        self.assertEqual(state["bought"], 1)
        self.assertEqual(session.refresh_shop.call_args.args, ())
        self.assertEqual(session.refresh_shop.call_args.kwargs, {"expected_mode": "free"})
        self.assertNotIn("degraded", state)

    def test_unreadable_refresh_twice_stops_refreshing_without_stopping_run(self):
        session = Mock(stopping=False)
        session.observe.return_value = board()
        blank = market(); blank["refresh_mode"] = "unknown"; blank["refresh_cost"] = None; blank["free_refreshes"] = None
        session.shop.side_effect = [blank, blank, board()]
        state = plan()
        self.assertEqual(run(session, state)["result"], "success")
        self.assertEqual(state["refreshed"], 0)
        self.assertEqual(state["degraded"][0]["field"], "mode")
        self.assertTrue(state["refresh_disabled"])
        session.refresh_shop.assert_not_called()

    def test_free_refresh_does_not_need_readable_gold(self):
        session = Mock(stopping=False)
        session.observe.side_effect = [board(), board()]
        page = market(); page["gold"] = None
        session.shop.side_effect = [page, board()]
        session.refresh_shop.return_value = market("白露")
        session.buy_character.return_value = {"result": "success", "evidence": {}}
        state = plan()
        self.assertEqual(run(session, state)["result"], "success")
        self.assertEqual(state["refreshed"], 1)

    def test_refresh_usable_requires_only_the_fields_the_mode_uses(self):
        paid = {"result": "success", "refresh_mode": "paid", "refresh_cost": 2, "gold": 5}
        self.assertTrue(refresh_usable(paid))
        self.assertFalse(refresh_usable({**paid, "refresh_cost": None}))
        self.assertEqual(refresh_gap({**paid, "refresh_cost": None}), "cost")
        self.assertFalse(refresh_usable({**paid, "gold": None}))
        self.assertEqual(refresh_gap({**paid, "gold": None}), "gold")
        free = {"result": "success", "refresh_mode": "free", "free_refreshes": 2, "gold": None}
        self.assertTrue(refresh_usable(free))
        self.assertFalse(refresh_usable({**free, "free_refreshes": None}))
        self.assertEqual(refresh_gap({**free, "free_refreshes": None}), "count")
        self.assertEqual(refresh_gap({"result": "failed"}), "frame")
        self.assertEqual(refresh_gap({"result": "success", "refresh_mode": "unknown"}), "mode")
