from pathlib import Path
import json
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from flow.opening_rules import evaluate, validate


NAMES = {"后台熄火", "能量逃逸", "第一位面强化", "侵蚀·第一位面强化"}


def sample(*rows, complete=True):
    return {"observed": list(rows), "complete": complete}


def plan():
    return {"version": 1, "name": "词条方案", "nodes": {
        "start": {"kind": "start", "next": "boss"},
        "boss": {"kind": "affix", "branches": [
            {"mode": "present", "target": "后台熄火", "next": "keep"},
            {"mode": "present", "target": "能量逃逸", "next": "restart"},
        ], "otherwise": "restart"},
        "keep": {"kind": "keep"},
        "restart": {"kind": "restart"},
    }}


class OpeningRulesTests(unittest.TestCase):
    def test_purchase_policies_and_legacy_exit_conflict(self):
        data = plan()
        del data["nodes"]["restart"]
        order = dict(mode="present", target="白露", quantity=10, refresh_limit=1, next="keep")
        data["nodes"]["boss"].update(kind="shop", branches=[order], otherwise=None)
        for policy, expected in (("required", "restart"), ("best_effort", "keep")):
            order["policy"] = policy
            for bought in (0, 3, 10):
                result = evaluate(data, {"shop": {"boss": bought}}, NAMES)
                self.assertEqual(result["decision"], "keep" if bought == 10 else expected)
        data["nodes"]["boss"]["otherwise"] = "keep"
        with self.assertRaisesRegex(ValueError, "购买方式"):
            validate(data, NAMES)
        data["nodes"]["boss"]["otherwise"] = None
        order["policy"] = "invalid"
        with self.assertRaisesRegex(ValueError, "购买方式"):
            validate(data, NAMES)

    def test_shop_orders_are_validated_and_simulated_by_node(self):
        data = plan()
        order = {"mode": "present", "target": "白露", "quantity": 2, "refresh_limit": 0, "next": "keep"}
        data["nodes"]["boss"].update(kind="shop", branches=[order])
        self.assertEqual(evaluate(data, {"shop": {"boss": 2}}, NAMES)["decision"], "keep")
        self.assertEqual(evaluate(data, {"shop": {"boss": 1}}, NAMES)["decision"], "restart")
        self.assertEqual(evaluate(data, {"shop": {}}, NAMES)["result"], "uncertain")
        for changes in ({"target": "未知角色"}, {"quantity": 0}, {"refresh_limit": -1},
                        {"mode": "absent"}, {"refresh_limit": True}):
            data["nodes"]["boss"]["branches"] = [{**order, **changes}]
            with self.assertRaisesRegex(ValueError, "刷商店"):
                validate(data, NAMES)
        data["nodes"]["boss"]["branches"] = [order, order]
        with self.assertRaises(ValueError):
            validate(data, NAMES)

    def test_advance_nodes_require_next_and_preview_in_order(self):
        rule = plan()
        nodes = rule["nodes"]
        nodes["boss"]["branches"][0]["next"] = "two"
        nodes["two"] = {"kind": "advance_1_2", "next": "three"}
        nodes["three"] = {"kind": "advance_1_3", "next": None}
        validate(rule, NAMES, ready=False)
        with self.assertRaisesRegex(ValueError, "出口未连接"):
            validate(rule, NAMES)
        nodes["three"]["next"] = "two"
        with self.assertRaisesRegex(ValueError, "循环"):
            validate(rule, NAMES)
        nodes["three"]["next"] = "keep"
        result = evaluate(rule, sample("后台熄火"), NAMES)
        self.assertEqual(result["decision"], "keep")
        self.assertEqual([s["target"] for s in result["path"] if "target" in s], ["1-2", "1-3"])

    def test_environment_branches_use_own_complete_three_card_sample(self):
        rule = plan()
        rule["nodes"]["boss"]["branches"][0]["next"] = "environment"
        rule["nodes"]["environment"] = {"kind": "environment", "branches": [
            {"mode": "present", "target": "经济过热", "next": "keep"},
        ], "otherwise": "restart"}
        samples = {"affix": sample("后台熄火"),
                   "environment": sample("经济过热", "火药味", "追击概念股")}
        result = evaluate(rule, samples, NAMES)
        self.assertEqual(result["decision"], "keep")
        samples["environment"] = sample("火药味", "追击概念股", "蓝海")
        self.assertEqual(evaluate(rule, samples, NAMES)["decision"], "restart")
        samples["environment"] = sample("火药味", "追击概念股")
        self.assertEqual(evaluate(rule, samples, NAMES)["result"], "uncertain")
        del samples["environment"]
        self.assertEqual(evaluate(rule, samples, NAMES)["result"], "uncertain")

    def test_new_named_stages_keep_candidates_and_owned_separate(self):
        for kind in ("partner", "character_owned", "equipment_owned"):
            with self.subTest(kind=kind):
                rule = plan()
                rule["nodes"]["boss"] = {"kind": kind, "branches": [
                    {"mode": "present", "target": "目标", "next": "keep"}], "otherwise": "restart"}
                self.assertEqual(evaluate(rule, {kind: sample("目标")}, NAMES)["decision"], "keep")
                self.assertEqual(evaluate(rule, {kind: sample("其他", complete=False)}, NAMES)["result"], "uncertain")
                self.assertEqual(evaluate(rule, {"affix": sample("目标")}, NAMES)["result"], "uncertain")

    def test_environment_selection_defaults_to_refresh_and_records_choice(self):
        rule = plan()
        rule["nodes"]["boss"] = {"kind": "environment_select", "branches": [
            {"mode": "present", "target": "目标", "next": "keep"}], "otherwise": "restart"}
        scene = {"environment": sample("目标", "其他", "第三项")}
        result = evaluate(rule, scene, NAMES)
        self.assertEqual(result["path"][1]["selection"], "目标")
        scene["environment"] = sample("其他", "第三项", "第四项")
        self.assertIn("刷新", evaluate(rule, scene, NAMES)["message"])
        scene["environment"]["refresh_exhausted"] = True
        self.assertEqual(evaluate(rule, scene, NAMES)["decision"], "restart")
        scene["environment"] = sample("其他", "第三项")
        scene["environment"]["refresh_exhausted"] = True
        self.assertEqual(evaluate(rule, scene, NAMES)["result"], "uncertain")

    def test_first_hit_wins_and_trace_records_branch(self):
        result = evaluate(plan(), sample("能量逃逸", "后台熄火"), NAMES)
        self.assertEqual(result, {"result": "success", "decision": "keep", "path": [
            {"node": "start", "exit": "next"}, {"node": "boss", "exit": 0}, {"node": "keep"}]})

    def test_incomplete_first_condition_stops_even_with_later_match(self):
        result = evaluate(plan(), sample("能量逃逸", complete=False), NAMES)
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(result["path"][-1], {"node": "boss"})
        self.assertIn("后台熄火", result["message"])

    def test_unread_rows_and_empty_samples_cannot_prove_absence(self):
        rule = plan()
        rule["nodes"]["boss"]["branches"][0]["mode"] = "absent"
        for rows in (("乱码",), (), ("能量逃逸", "")):
            with self.subTest(rows=rows):
                self.assertEqual(evaluate(rule, sample(*rows), NAMES)["result"], "uncertain")
        self.assertEqual(evaluate(rule, sample("能量逃逸"), NAMES)["decision"], "keep")

    def test_prefix_noise_can_confirm_presence_but_not_absence(self):
        self.assertEqual(evaluate(plan(), sample("哈后台熄火"), NAMES)["decision"], "keep")
        rule = plan()
        rule["nodes"]["boss"]["branches"].reverse()
        self.assertEqual(evaluate(rule, sample("哈后台熄火"), NAMES)["result"], "uncertain")

    def test_long_affix_does_not_match_contained_short_name(self):
        rule = plan()
        rule["nodes"]["boss"]["branches"][0]["target"] = "第一位面强化"
        result = evaluate(rule, sample("侵蚀第一位面强化"), NAMES)
        self.assertEqual(result["path"][1]["exit"], "otherwise")
        self.assertEqual(result["decision"], "restart")
        result = evaluate(rule, sample("哈第一位面强化"), NAMES)
        self.assertEqual(result["result"], "uncertain")

    def test_two_names_that_normalize_to_one_row_are_ambiguous(self):
        rule = plan()
        rule["nodes"]["boss"]["branches"][0]["target"] = "侵蚀·第一位面强化"
        names = NAMES | {"侵蚀第一位面强化"}
        result = evaluate(rule, sample("侵蚀第一位面强化"), names)
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(result["path"][-1], {"node": "boss"})

    def test_two_consecutive_nodes_share_the_stage_observation(self):
        rule = plan()
        rule["nodes"]["boss"]["branches"][0]["next"] = "second"
        rule["nodes"]["second"] = {"kind": "affix", "branches": [
            {"mode": "absent", "target": "能量逃逸", "next": "keep"},
        ], "otherwise": "restart"}
        result = evaluate(rule, sample("后台熄火"), NAMES)
        self.assertEqual([step["node"] for step in result["path"]], ["start", "boss", "second", "keep"])

    def test_draft_can_be_saved_but_cannot_run(self):
        rule = plan()
        rule["nodes"]["boss"]["otherwise"] = None
        self.assertEqual(validate(rule, NAMES, ready=False), "start")
        with self.assertRaisesRegex(ValueError, "出口未连接"):
            validate(rule, NAMES)

    def test_legacy_supply_candidates_can_be_edited_but_not_run(self):
        cli = Path(__file__).resolve().parents[1] / "tools" / "cw.py"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "旧方案.json"
            for kind in ("character_candidate", "equipment_candidate"):
                with self.subTest(kind=kind):
                    rule = plan()
                    rule["nodes"]["boss"]["kind"] = kind
                    self.assertEqual(validate(rule, NAMES, ready=False), "start")
                    path.write_text(json.dumps(rule, ensure_ascii=False), encoding="utf-8")
                    result = subprocess.run([sys.executable, cli, "opening-run", path], capture_output=True,
                                            encoding="utf-8", timeout=10,
                                            env={**os.environ, "PYTHONIOENCODING": "utf-8"})
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("刷开局截至 1-3 备战，请移除节点 boss", result.stderr)

    def test_invalid_graphs_are_rejected_at_the_file_boundary(self):
        cases = [
            ("循环", lambda nodes: nodes["boss"].update(otherwise="boss")),
            ("无法到达", lambda nodes: nodes.update(orphan={"kind": "keep"})),
            ("开始节点不能接收", lambda nodes: nodes["boss"].update(otherwise="start")),
            ("不存在", lambda nodes: nodes["boss"].update(otherwise="missing")),
            ("对象", lambda nodes: nodes.update(keep=[])),
            ("不支持", lambda nodes: nodes["boss"].update(kind="equipment")),
        ]
        for message, modify in cases:
            with self.subTest(message=message):
                rule = plan()
                modify(rule["nodes"])
                with self.assertRaisesRegex(ValueError, message):
                    validate(rule, NAMES)

    def test_cli_uncertain_keeps_json_and_reports_stage_on_stderr(self):
        cli = Path(__file__).resolve().parents[1] / "tools" / "cw.py"
        with TemporaryDirectory() as directory:
            paths = [Path(directory) / name for name in ("方案.json", "样本.json")]
            paths[0].write_text(json.dumps(plan(), ensure_ascii=False), encoding="utf-8")
            paths[1].write_text(json.dumps(sample("能量逃逸", complete=False)), encoding="utf-8")
            result = subprocess.run([sys.executable, cli, "opening-check", paths[0], "--sample", paths[1]],
                                    capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["result"], "uncertain")
        self.assertIn("opening-check stage='boss'", result.stderr)

    def test_cli_malformed_files_return_a_single_diagnostic_line(self):
        cli = Path(__file__).resolve().parents[1] / "tools" / "cw.py"
        cases = [
            ('{"nodes":{},"nodes":{}}', "字段 'nodes' 重复"),
            ("[" * 4000 + "]" * 4000, "嵌套过深"),
            (json.dumps({"version": 1, "name": "文本", "nodes": {"\n\x1b[2J": []}}), "需要对象"),
        ]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "方案.json"
            for contents, message in cases:
                with self.subTest(message=message):
                    path.write_text(contents, encoding="utf-8")
                    result = subprocess.run([sys.executable, cli, "opening-check", path], capture_output=True,
                                            encoding="utf-8", timeout=10)
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(json.loads(result.stdout)["result"], "failed")
                    self.assertIn(message, result.stderr)
                    self.assertEqual(len(result.stderr.splitlines()), 1)
                    self.assertNotIn("\x1b", result.stderr)

    def test_cli_reports_the_unreadable_sample_path(self):
        cli = Path(__file__).resolve().parents[1] / "tools" / "cw.py"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "正常方案.json"
            path.write_text(json.dumps(plan(), ensure_ascii=False), encoding="utf-8")
            result = subprocess.run([sys.executable, cli, "opening-check", path, "--sample",
                                     Path(directory) / "缺少的样本.json"],
                                    capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(json.loads(result.stdout)["result"], "failed")
        self.assertIn("缺少的样本.json", result.stderr)
        self.assertNotIn("正常方案.json", result.stderr)
