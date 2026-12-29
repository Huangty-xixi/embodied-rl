"""Standard-library tests using generated records only."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import screen


def policy(weight=-1, minimum=1):
    return {"window": "turn", "min_groups": minimum, "candidates": [
        {"id": "track", "label": "跟踪", "weights": {"yaw_mae": weight}, "epsilon": .0001}
    ]}


def sample(run, passed, error, index=0, **condition):
    return dict(run=run, suite="corner", index=index, condition=condition or {"road": "A"},
                passed=passed, features={"yaw_mae": error})


class RankingTest(unittest.TestCase):
    def setUp(self):
        self.records = [sample("a", True, .02), sample("b", False, .07)]

    def test_order_and_reversal(self):
        correct = screen.rank(self.records, policy())
        wrong = screen.rank(self.records, policy(weight=1))
        self.assertEqual(correct["candidates"][0]["verdict"], "可研究")
        result = wrong["candidates"][0]
        self.assertEqual(result["verdict"], "反例")
        self.assertEqual(result["worse"], 1)
        self.assertAlmostEqual(result["worst_pair"]["delta"], -.05)
        self.assertIn("倒序", screen.render(wrong))

    def test_empty_incomplete_and_ties(self):
        for records in ([], self.records[:1], self.records[1:]):
            report = screen.rank(records, policy())
            self.assertEqual(report["summary"]["pairs"], 0)
            self.assertEqual(report["candidates"][0]["verdict"], "证据不足")
            self.assertTrue(report["issues"])
        self.assertEqual(screen.rank(self.records, policy(minimum=2))["candidates"][0]["verdict"], "证据不足")
        self.records[1]["features"]["yaw_mae"] = .02001
        result = screen.rank(self.records, policy())["candidates"][0]
        self.assertEqual((result["ties"], result["verdict"]), (1, "证据不足"))

    def test_bad_rows_do_not_upgrade_clean_subset(self):
        for key in self.records[0]:
            with self.subTest(key=key):
                bad = sample("c", False, .1)
                del bad[key]
                result = screen.rank(self.records + [bad], policy())
                self.assertEqual(result["candidates"][0]["verdict"], "证据不足")
                self.assertEqual(result["summary"]["traces"], 2)
        for value in (None, float("nan"), float("inf"), float("-inf"), True, "0.5", -.1):
            with self.subTest(value=value):
                report = screen.rank(self.records + [sample("c", False, value)], policy())
                self.assertTrue(report["issues"])
                json.dumps(report, allow_nan=False)
        self.records[0]["features"] = {}
        self.assertEqual(screen.rank(self.records, policy())["summary"]["pairs"], 0)

    def test_duplicate_run_and_mismatched_condition(self):
        bad = deepcopy(self.records)
        bad[1]["condition"]["road"] = "B"
        self.assertEqual(screen.rank(bad, policy())["summary"]["pairs"], 0)
        bad = deepcopy(self.records)
        bad[1]["suite"] = "other"
        self.assertEqual(screen.rank(bad, policy())["summary"]["pairs"], 0)
        result = screen.rank(self.records + self.records, policy())
        self.assertEqual(result["summary"]["pairs"], 1)
        self.assertTrue(result["issues"])

    def test_group_weighting(self):
        records = self.records + [sample("c", False, .04), sample("d", False, .05),
                                  sample("a", True, .05, 1, road="B"),
                                  sample("b", False, .01, 1, road="B")]
        result = screen.rank(records, policy())["candidates"][0]
        self.assertEqual((result["better"], result["worse"]), (3, 1))
        self.assertAlmostEqual(result["group_win_rate"], .5)

    def test_duplicate_display_names_with_distinct_ids(self):
        for name in ("跟踪", " 跟踪 "):
            cfg = policy()
            cfg["candidates"].append(dict(cfg["candidates"][0], id="another", label=name))
            with self.assertRaisesRegex(ValueError, "显示名重复"):
                screen.rank(self.records, cfg)

    def test_missing_conditions_are_aggregated_and_block_positive_verdict(self):
        records = self.records + [sample("a", True, .02, i, road=f"road{i}") for i in range(1, 6)]
        report = screen.rank(records, policy())
        self.assertEqual(report["summary"]["pairs"], 1)
        self.assertEqual(report["candidates"][0]["verdict"], "证据不足")
        self.assertEqual(len(report["issues"]), 1)
        self.assertIn("缺少 5 个", report["issues"][0])
        self.assertIn("例如 b", report["issues"][0])
        self.assertIn("corner #1", report["issues"][0])

    def test_swapped_indices_with_same_condition_set_block_positive_verdict(self):
        records = self.records + [sample("a", True, .02, 1, road="B"),
                                  sample("b", False, .07, 0, road="B")]
        records[1]["index"] = 1
        report = screen.rank(records, policy())
        self.assertEqual(report["summary"]["pairs"], 2)
        self.assertEqual(report["candidates"][0]["verdict"], "证据不足")
        self.assertEqual(len(report["issues"]), 1)
        self.assertIn("工况冲突", report["issues"][0])

    def test_local_indices_across_runs_and_reuse_across_suites(self):
        self.records[1]["index"] = 7
        other = [dict(row, suite="brake", condition={"road": "B"}) for row in self.records]
        report = screen.rank(self.records + other, policy())
        self.assertFalse(report["issues"])
        self.assertEqual(report["summary"]["pairs"], 2)
        self.assertEqual(report["candidates"][0]["verdict"], "可研究")
        self.assertIn("所有批次都缺失", screen.render(report))

    def test_window_mismatch_and_weighted_terms(self):
        for row in self.records:
            row["window"] = "turn"
            row["features"]["tilt_mean"] = 1. if row["passed"] else .1
        cfg = policy()
        cfg["candidates"][0]["weights"]["tilt_mean"] = -.5
        self.assertEqual(screen.rank(self.records, cfg)["candidates"][0]["verdict"], "反例")
        self.records[1]["window"] = "other"
        self.assertEqual(screen.rank(self.records, cfg)["summary"]["pairs"], 0)

    def test_no_outcome_or_code_in_config(self):
        for key in ("passed", "fault", "steps", "ok", "run", "any_expression()"):
            cfg = policy()
            cfg["candidates"][0]["weights"] = {key: 1}
            with self.assertRaises(ValueError):
                screen.rank(self.records, cfg)
        for invalid in (0, float("inf"), "1+1"):
            with self.assertRaises(ValueError):
                screen.rank(self.records, policy(weight=invalid))
        self.records[0]["features"]["fault"] = 1
        self.assertEqual(screen.rank(self.records, policy())["summary"]["pairs"], 0)

    def test_features_from_fixed_window(self):
        columns = dict(vx=[-1, -2], vx_cmd=[-2, -2], w=[-.5, -.1], w_cmd=[-.5, -.5],
                       error=[.1, .2], tilt=[1, -2], speed_xy=[1, 2])
        features = screen.extract_features(columns)
        self.assertEqual(features["vx_mae"], .5)
        self.assertAlmostEqual(features["yaw_mae"], .2)
        self.assertEqual(features["tilt_mean"], 1.5)
        self.assertEqual(features["joint_peak"], .2)
        for v in ([], [1], [1, float("nan")]):
            with self.assertRaises(ValueError):
                screen.extract_features(dict(columns, w=v))

    def test_cli(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            for filename, payload in [("input.json", self.records), ("policy.json", policy())]:
                (folder / filename).write_text(json.dumps(payload), encoding="utf-8")
            cmd = [sys.executable, "-B", "-X", "utf8", str(Path(screen.__file__).resolve()),
                   "input.json", "--config", "policy.json", "--json"]
            proc = subprocess.run(cmd, cwd=folder, capture_output=True, check=True)
            self.assertEqual(json.loads(proc.stdout), screen.rank(self.records, policy()))

    def test_cli_rejects_duplicate_keys_in_samples_and_config(self):
        sample_json, config_json = json.dumps(self.records), json.dumps(policy())
        cases = [
            (sample_json.replace('"yaw_mae":', '"yaw_mae": 1, "yaw_mae":', 1), config_json),
            (sample_json, config_json.replace('"yaw_mae":', '"yaw_mae": 1, "yaw_mae":', 1)),
            (sample_json, config_json.replace('"window":', '"window": "other", "window":', 1)),
        ]
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            cmd = [sys.executable, "-B", "-X", "utf8", str(Path(screen.__file__).resolve()),
                   "samples.json", "--config", "config.json", "--json"]
            for records, config in cases:
                (folder / "samples.json").write_text(records, encoding="utf-8")
                (folder / "config.json").write_text(config, encoding="utf-8")
                proc = subprocess.run(cmd, cwd=folder, capture_output=True, encoding="utf-8")
                self.assertEqual(proc.returncode, 2)
                self.assertIn("JSON 键重复", proc.stderr)
                self.assertFalse(proc.stdout)


if __name__ == "__main__":
    unittest.main()
