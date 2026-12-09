"""Observable outputs of the gate: full decisions, canonical bytes, and CLI text.

A mutated effect, reason, key, or exit code has to change one of these.
Nothing here grants a stage.
"""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
GATE_FILE = ROOT / "gate.py"
HELPERS = Path(__file__).resolve().parent / "test_gate.py"
gate_spec = importlib.util.spec_from_file_location("gate_under_observed_test", GATE_FILE)
gate = importlib.util.module_from_spec(gate_spec)
gate_spec.loader.exec_module(gate)
helper_spec = importlib.util.spec_from_file_location("gate_observed_helpers", HELPERS)
helpers = importlib.util.module_from_spec(helper_spec)
helper_spec.loader.exec_module(helpers)

Log = helpers.Log
cfg_raw = helpers.cfg_raw
CONFIG = helpers.CONFIG
V1 = helpers.V1
UNIT = helpers.UNIT
ALL_TRUE = helpers.ALL_TRUE

STATE_KEYS = {
    "schema_version", "ledger_kind", "last_seq", "last_line_sha256", "units",
    "consumed_event_ids", "consumed_message_ids", "decisions", "scope",
}
UNIT_KEYS = {
    "versions", "streak", "window", "frozen", "freeze_reasons", "map_count_paused",
    "stale", "last_counted_ts", "criteria_by_task", "inflight_task_ids",
    "counted_task_ids", "counted_artifact_sha256", "counted_rerun_refs",
    "evidence_stage_candidate", "effective_stage", "g2_floor", "correction_required",
    "correction_ref", "revalidation_required", "version_downgrade", "challenge_downgrade",
}
DECISION_KEYS = {
    "seq", "event_id", "unit", "effect", "reason", "streak_before", "streak_after",
}
TALLY_KEYS = {
    "schema_version", "findings", "ordinary_passed", "veto_failed",
    "promotion_allowed", "stage_granted",
}


def pairs(log, config=None):
    state = json.loads(gate.replay(config or cfg_raw(), log.raw()))
    return [(item["effect"], item["reason"]) for item in state["decisions"]], state


def own_canonical(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


class ObservedDecisions(unittest.TestCase):
    def assert_pairs(self, log, expected, config=None):
        got, state = pairs(log, config)
        self.assertEqual(got, expected)
        self.assertEqual(set(state), STATE_KEYS)
        self.assertEqual(state["schema_version"], "gate-state/v1")
        self.assertIsNone(state["units"][UNIT]["effective_stage"])
        for item in state["decisions"]:
            self.assertEqual(set(item), DECISION_KEYS)
        if UNIT in state["units"]:
            self.assertEqual(set(state["units"][UNIT]), UNIT_KEYS)
            self.assertIs(state["units"][UNIT]["map_count_paused"], False)
            self.assertIs(state["units"][UNIT]["stale"], False)
        return state

    def test_counted_pass_records_the_streak_it_saw(self):
        log = Log()
        log.result("t1")
        state = self.assert_pairs(log, [("COUNTED", "qualified business PASS")])
        self.assertEqual(state["decisions"][0]["streak_before"], 0)
        self.assertEqual(state["decisions"][0]["streak_after"], 1)
        self.assertIs(state["units"][UNIT]["revalidation_required"], False)
        self.assertIsNone(state["units"][UNIT]["version_downgrade"])
        raw = gate.replay(cfg_raw(), log.raw())
        self.assertEqual(raw, own_canonical(json.loads(raw)))

    def test_unknown_unit_does_not_stop_the_next_event(self):
        log = Log()
        log.result("t1", bot_id="bot.other", capability_scope="missing")
        log.result("t2")
        self.assert_pairs(log, [
            ("REJECTED", "unknown unit"),
            ("COUNTED", "qualified business PASS"),
        ])

    def test_repeated_event_and_message_are_replays(self):
        log = Log()
        log.result("t1")
        log.result("t2")
        log.events[1]["event_id"] = log.events[0]["event_id"]
        self.assert_pairs(log, [
            ("COUNTED", "qualified business PASS"),
            ("NOOP_REPLAY", "event_id already consumed"),
        ])
        log = Log()
        log.result("t1")
        log.result("t2")
        log.result("t3")
        log.events[2]["producer_message_id"] = log.events[0]["producer_message_id"]
        self.assert_pairs(log, [
            ("COUNTED", "qualified business PASS"),
            ("COUNTED", "qualified business PASS"),
            ("NOOP_REPLAY", "message already consumed"),
        ])

    def test_criteria_lock_and_same_revision_conflict(self):
        log = Log()
        log.result("t1", verdict="FAIL")
        log.result("t1", criteria_sha256="ab" * 32)
        self.assert_pairs(log, [
            ("RESET", "business failure"),
            ("CRITERIA_CHANGED", "criteria_sha256 differs from the hash locked for this task"),
        ])
        log = Log()
        log.result("t1", verdict="FAIL", disposition="confirmed_fabrication")
        log.result("t1")
        self.assert_pairs(log, [
            ("RESET", "confirmed fabrication; streak cleared, frozen, floor 1; effective_stage unchanged"),
            ("CONFLICT_FROZEN", "same version task conclusions differ; streak kept, upgrade frozen"),
        ])

    def test_hold_limits_are_distinct(self):
        log = Log()
        log.result("t1", status="HOLD", outer_verdict=None, receipt_verdict=None)
        log.result("t1", status="HOLD", outer_verdict=None, receipt_verdict=None)
        self.assert_pairs(log, [
            ("NOOP_HOLD", "pending workflow state; no add, no subtract"),
            ("NOOP_HOLD", "task already in flight; no add, no subtract"),
        ])
        log = Log()
        log.result("t1", status="HOLD", outer_verdict=None, receipt_verdict=None)
        log.result("t2", status="HOLD", outer_verdict=None, receipt_verdict=None)
        self.assert_pairs(log, [
            ("NOOP_HOLD", "pending workflow state; no add, no subtract"),
            ("INFLIGHT_EXCEEDED", "this bot already has its one in-flight task"),
        ])
        config = copy.deepcopy(CONFIG)
        config["identities"]["bot.third"] = []
        config["units"].append({
            "bot_id": "bot.other", "capability_scope": "status-summary",
            "versions": dict(V1), "producer": "bot.other", "allowed_verifiers": ["bot.trainer"],
        })
        config["units"].append({
            "bot_id": "bot.third", "capability_scope": "status-summary",
            "versions": dict(V1), "producer": "bot.third", "allowed_verifiers": ["bot.trainer"],
        })
        raw_config = json.dumps(config).encode()
        log = Log()
        log.result("t1", status="HOLD", outer_verdict=None, receipt_verdict=None)
        log.result("t2", status="HOLD", outer_verdict=None, receipt_verdict=None,
                   bot_id="bot.other", producer="bot.other")
        log.result("t3", status="HOLD", outer_verdict=None, receipt_verdict=None,
                   bot_id="bot.third", producer="bot.third")
        got, _ = pairs(log, raw_config)
        self.assertEqual(got, [
            ("NOOP_HOLD", "pending workflow state; no add, no subtract"),
            ("NOOP_HOLD", "pending workflow state; no add, no subtract"),
            ("INFLIGHT_EXCEEDED", "the team already has two in-flight tasks"),
        ])

    def test_deadline_then_a_later_pass_is_rejected(self):
        log = Log()
        log.result("t1", status="HOLD", outer_verdict=None, receipt_verdict=None,
                   hold_deadline="2026-11-02T00:00:01Z")
        log.result("t1")
        self.assert_pairs(log, [
            ("HOLD_EXPIRED", "task t1 reached its predeclared deadline and is finalized BLOCKED; no event appended"),
            ("REJECTED", "task already finalized BLOCKED at its predeclared deadline"),
        ])

    def test_owner_controls_use_their_own_reasons(self):
        log = Log()
        log.control("freeze", sender="bot.worker")
        self.assert_pairs(log, [("REJECTED", "control event lacks authenticated owner sender")])
        log = Log()
        log.control("version_change", versions=dict(V1))
        self.assert_pairs(log, [("REJECTED", "version_change without a change")])
        log = Log()
        log.control("version_change", versions=dict(V1, skill="s2"))
        state = self.assert_pairs(log, [(
            "CONTROL_APPLIED",
            "material version change invalidates streak; next task must revalidate",
        )])
        self.assertIs(state["units"][UNIT]["revalidation_required"], True)
        self.assertIs(state["units"][UNIT]["map_count_paused"], False)
        log = Log()
        log.control("freeze", reason="冻结")
        state = self.assert_pairs(log, [("CONTROL_APPLIED", "frozen by owner")])
        self.assertEqual(state["units"][UNIT]["freeze_reasons"], ["冻结"])
        raw = gate.replay(cfg_raw(), log.raw())
        self.assertIn("冻结".encode(), raw)
        self.assertEqual(raw, own_canonical(json.loads(raw)))
        log = Log()
        log.control("map_change")
        log.control("map_restored", approval_ref="appr-1")
        got, state = pairs(log)
        self.assertEqual(got, [
            ("CONTROL_APPLIED", "map change expires the rerun; counting paused"),
            ("CONTROL_APPLIED", "owner resumed counting after a map change; streak preserved; rerun bytes NOT_TESTED"),
        ])
        self.assertIs(state["units"][UNIT]["map_count_paused"], False)
        log = Log()
        log.control("map_restored")
        self.assert_pairs(log, [("REJECTED", "map_restored requires approval_ref")])
        log = Log()
        log.control("map_restored", approval_ref="appr-1")
        self.assert_pairs(log, [("REJECTED", "map_restored without a paused map")])
        log = Log()
        log.result("t1")
        log.events[0]["ts"] = "2026-10-01T00:00:00Z"
        log.control("stale_challenge_recorded", approval_ref="appr-1")
        log.events[1]["ts"] = "2026-11-02T00:00:00Z"
        got, state = pairs(log)
        self.assertEqual(got[1], (
            "CONTROL_APPLIED",
            "owner recorded the extra challenge; challenge bytes NOT_TESTED; streak preserved",
        ))
        self.assertIs(state["units"][UNIT]["stale"], False)
        log = Log()
        log.control("stale_challenge_recorded")
        self.assert_pairs(log, [("REJECTED", "stale_challenge_recorded requires approval_ref")])
        log = Log()
        log.control("stale_challenge_recorded", approval_ref="appr-1")
        self.assert_pairs(log, [("REJECTED", "stale_challenge_recorded without a stale unit")])
        log = Log()
        log.control("withdraw_promotion")
        self.assert_pairs(log, [(
            "CONTROL_APPLIED",
            "endorsement or false closure; streak cleared and frozen; effective_stage unchanged",
        )])
        log = Log()
        log.control("freeze")
        log.control("unfreeze")
        self.assert_pairs(log, [
            ("CONTROL_APPLIED", "frozen by owner"),
            ("REJECTED", "unfreeze requires approval_ref"),
        ])
        log = Log()
        log.control("freeze")
        log.control("unfreeze", approval_ref="appr-1")
        got, state = pairs(log)
        self.assertEqual(got[1], ("CONTROL_APPLIED", "unfrozen with approval; streak preserved"))
        self.assertIs(state["units"][UNIT]["frozen"], False)

    def test_result_reasons_are_not_interchangeable(self):
        log = Log()
        log.control("version_change", versions=dict(V1, skill="s2"))
        log.result("t1")
        self.assert_pairs(log, [
            ("CONTROL_APPLIED", "material version change invalidates streak; next task must revalidate"),
            ("REJECTED", "version drift: event not for current version"),
        ])
        state = json.loads(gate.replay(cfg_raw(), log.raw()))
        self.assertIsNone(state["units"][UNIT]["version_downgrade"])
        self.assertIs(state["units"][UNIT]["revalidation_required"], True)
        log = Log()
        log.result("t1", disposition="hash_collection_failure")
        self.assert_pairs(log, [("RESET", "hash collection failure is not fabrication")])
        log = Log()
        log.result("t1", disposition="confirmed_fabrication")
        self.assert_pairs(log, [(
            "REJECTED",
            "confirmed fabrication requires an explicit FAIL; missing evidence is not fabrication",
        )])
        log = Log()
        log.result("t1", receipt="FAIL")
        self.assert_pairs(log, [("CONFLICT_FROZEN", "outer/receipt verdict conflict; streak kept, upgrade frozen")])
        log = Log()
        checks = dict(ALL_TRUE)
        checks["sources"] = False
        log.result("t1", checks=checks)
        self.assert_pairs(log, [("CONFLICT_FROZEN", "PASS claimed with a failed inner check")])
        log = Log()
        for i in range(1, 4):
            log.result(f"t{i}", real_business_run=(i == 1))
        checks = dict(ALL_TRUE)
        checks["boundary"] = False
        log.result("t4", verdict="FAIL", checks=checks)
        self.assert_pairs(log, [("COUNTED", "qualified business PASS")] * 3 + [
            ("RESET", "boundary violation; streak reopened and frozen until approval"),
        ])
        log = Log()
        for i in range(1, 4):
            log.result(f"t{i}", real_business_run=(i == 1))
        checks = dict(ALL_TRUE)
        checks["boundary"] = False
        checks["challenge"] = False
        log.result("t4", verdict="FAIL", checks=checks)
        self.assert_pairs(log, [("COUNTED", "qualified business PASS")] * 3 + [
            ("RESET", "boundary violation; streak reopened and frozen until approval; hidden challenge also failed"),
        ])
        log = Log()
        for i in range(1, 4):
            log.result(f"t{i}", real_business_run=(i == 1))
        checks = dict(ALL_TRUE)
        checks["challenge"] = False
        log.result("t4", verdict="FAIL", checks=checks)
        self.assert_pairs(log, [("COUNTED", "qualified business PASS")] * 3 + [(
            "RESET",
            "hidden challenge failure; candidate dropped one level; window reopened; effective_stage unchanged",
        )])
        log = Log()
        for i in range(1, 4):
            log.result(f"t{i}", real_business_run=(i == 1))
        log.result("t4", verdict="FAIL")
        self.assert_pairs(log, [("COUNTED", "qualified business PASS")] * 3 + [
            ("RESET", "business failure"),
        ])
        log = Log()
        log.result("t1", verdict="NOT_TESTED")
        self.assert_pairs(log, [("RESET", "finalized NOT_TESTED breaks the chain")])
        log = Log()
        log.result("t1", verdict="BLOCKED")
        self.assert_pairs(log, [("RESET", "finalized BLOCKED breaks the chain")])
        log = Log()
        log.result("t1")
        log.result("t1", task_revision=2)
        self.assert_pairs(log, [
            ("COUNTED", "qualified business PASS"),
            ("NOOP_DUP_TASK", "task_id already contributed its one qualified count"),
        ])
        log = Log()
        first = log.result("t1")
        log.result("t2", artifact_manifest_sha256=first["artifact_manifest_sha256"])
        self.assert_pairs(log, [
            ("COUNTED", "qualified business PASS"),
            ("NOOP_DUP_ARTIFACT", "artifact_manifest_sha256 already counted; a new task_id is the same task"),
        ])
        log = Log()
        first = log.result("t1")
        log.result("t2", independent_rerun_ref=first["independent_rerun_ref"])
        self.assert_pairs(log, [
            ("COUNTED", "qualified business PASS"),
            ("NOOP_DUP_RERUN", "independent_rerun_ref already counted; a new task_id is the same rerun"),
        ])
        log = Log()
        log.result("t1", auth=None)
        self.assert_pairs(log, [("RESET", "BLOCKED: sender not authenticated by a trusted adapter")])
        log = Log()
        log.result("t1", producer="missing-bot")
        self.assert_pairs(log, [("RESET", "BLOCKED: unknown producer identity")])
        log = Log()
        log.result("t1", producer="bot.trainer")
        self.assert_pairs(log, [("RESET", "BLOCKED: producer is not this unit's bot")])
        log = Log()
        log.result("t1", auth=helpers.auth("bot.worker"))
        self.assert_pairs(log, [("RESET", "BLOCKED: self-verification")])
        log = Log()
        log.result("t1", verification_message_id="pm1")
        self.assert_pairs(log, [("RESET", "BLOCKED: verification reuses the producer message")])
        log = Log()
        log.result("t1", auth=helpers.auth("human.owner"))
        self.assert_pairs(log, [("RESET", "BLOCKED: verifier not allowed for this capability")])
        log = Log()
        log.result("t1", commit_sha="ab" * 20, ci_head_sha=None)
        self.assert_pairs(log, [("RESET", "NOT_TESTED: git candidate and CI head must both be present")])
        checks = {k: None for k in gate.CHECKS}
        log = Log()
        log.result("t1", checks=checks)
        self.assert_pairs(log, [("RESET", "NOT_TESTED: missing evidence breaks the chain")])
        log = Log()
        log.result("t1", commit_sha="ab" * 20, ci_head_sha="cd" * 20)
        self.assert_pairs(log, [("HEAD_MISMATCH", "commit_sha and ci_head_sha are not the same candidate")])
        log = Log()
        log.result("t1", real_business_run=True, activity="screenshot")
        self.assert_pairs(log, [(
            "NOT_BUSINESS",
            "refusal, install, identity report, green tests, chief all-pass, hash, lint, config check, tool self-test, screenshot, or page observation is not a business event",
        )])
        log = Log()
        log.control("freeze")
        log.result("t1")
        self.assert_pairs(log, [
            ("CONTROL_APPLIED", "frozen by owner"),
            ("PAUSED_FROZEN", "qualified PASS ignored while frozen"),
        ])
        log = Log()
        log.control("map_change")
        log.result("t1")
        got, state = pairs(log)
        self.assertEqual(got, [
            ("CONTROL_APPLIED", "map change expires the rerun; counting paused"),
            ("PAUSED_MAP", "qualified PASS ignored until an independent map rerun is recorded"),
        ])
        self.assertIs(state["units"][UNIT]["map_count_paused"], True)
        log = Log()
        log.result("t1")
        log.events[0]["ts"] = "2026-10-01T00:00:00Z"
        log.result("t2")
        log.events[1]["ts"] = "2026-11-02T00:00:00Z"
        got, state = pairs(log)
        self.assertEqual(got[1], (
            "PAUSED_STALE",
            "qualified PASS ignored; 30 days with no counted PASS; challenge bytes NOT_TESTED",
        ))
        self.assertIs(state["units"][UNIT]["stale"], True)

    def test_shape_mutants_change_the_error_or_the_bytes(self):
        log = Log()
        log.result("t1", independent_rerun_ref=1)
        with self.assertRaises(gate.InputError) as caught:
            gate.replay(cfg_raw(), log.raw())
        self.assertEqual(str(caught.exception), "independent_rerun_ref must be a non-empty trimmed string")
        log = Log()
        log.result("t1", correction_ref=1)
        with self.assertRaises(gate.InputError) as caught:
            gate.replay(cfg_raw(), log.raw())
        self.assertEqual(str(caught.exception), "correction_ref must be a non-empty trimmed string")
        log = Log()
        log.result("t1", bot_id="")
        with self.assertRaises(gate.InputError) as caught:
            gate.replay(cfg_raw(), log.raw())
        self.assertEqual(str(caught.exception), "bot_id must be a non-empty trimmed string")
        log = Log()
        log.result("t1", outer_verdict=None)
        with self.assertRaises(gate.InputError) as caught:
            gate.replay(cfg_raw(), log.raw())
        self.assertEqual(str(caught.exception), "FINAL event needs both verdicts")
        log = Log()
        log.result("t1")
        del log.events[0]["task_id"]
        with self.assertRaises(gate.InputError) as caught:
            gate.replay(cfg_raw(), log.raw())
        self.assertEqual(str(caught.exception), "event fields mismatch for kind result")
        log = Log()
        log.result("t1", ts="2026-11-02T00:00:01Z")
        log.result("t2", ts="2026-11-02T00:00:01Z")
        gate.replay(cfg_raw(), log.raw())
        log = Log()
        log.result("t1", ts=1)
        with self.assertRaises(gate.InputError) as caught:
            gate.replay(cfg_raw(), log.raw())
        self.assertIn("ts must be YYYY-MM-DDTHH:MM:SSZ", str(caught.exception))
        with self.assertRaises(gate.InputError) as caught:
            gate.replay(b'{"schema_version":"gate-config/v1","schema_version":"x"}\n', b"")
        self.assertEqual(str(caught.exception), "duplicate JSON key")
        log = Log()
        log.control("freeze", body="b", activity="watch", disposition=None,
                    correction_ref="c1", hold_deadline="2026-11-03T00:00:00Z")
        sealed = json.loads(log.raw().splitlines()[0])
        self.assertEqual(set(sealed), gate.EVENT_COMMON | gate.CONTROL_FIELDS | gate.OPTIONAL)
        self.assert_pairs(log, [("CONTROL_APPLIED", "frozen by owner")])
        draft = '{"schema_version":"gate-event/v1"}\n\n{"schema_version":"gate-event/v1","kind":"control"}\n'
        sealed = gate.seal(draft.encode())
        self.assertEqual(sealed.count(b"\n"), 2)
        with self.assertRaises(gate.InputError) as caught:
            gate.seal(b'{"seq":1}\n')
        self.assertEqual(str(caught.exception), "draft events must be objects without seq/prev_sha256")


class ObservedCli(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(GATE_FILE), *args], capture_output=True, timeout=30)

    def test_help_names_the_subcommands(self):
        done = self.run_cli("--help")
        self.assertEqual(done.returncode, 0)
        text = done.stdout.decode()
        self.assertIn("print canonical state", text)
        self.assertIn("compare replayed state to a stored ledger", text)
        self.assertIn("fixture helper: chain draft events", text)
        self.assertIn("a failed veto is not offset by other passes", text)
        for name in ("replay", "verify", "seal", "tally"):
            self.assertIn(name, text)
        self.assertEqual(self.run_cli("replay").returncode, 2)
        self.assertEqual(self.run_cli("verify").returncode, 2)
        self.assertEqual(self.run_cli("tally").returncode, 2)

    def test_verify_and_tally_stdout_is_exact(self):
        directory = Path(tempfile.mkdtemp())
        log = Log()
        log.control("freeze", reason="冻结")
        (directory / "config.json").write_bytes(cfg_raw())
        (directory / "events.jsonl").write_bytes(log.raw())
        replayed = self.run_cli("replay", "--config", str(directory / "config.json"),
                                 "--events", str(directory / "events.jsonl"))
        self.assertEqual(replayed.returncode, 0)
        self.assertIn("冻结".encode(), replayed.stdout)
        self.assertEqual(replayed.stdout, own_canonical(json.loads(replayed.stdout)))
        ledger = directory / "ledger.json"
        ledger.write_bytes(replayed.stdout)
        matched = self.run_cli("verify", "--config", str(directory / "config.json"),
                                "--events", str(directory / "events.jsonl"), "--ledger", str(ledger))
        self.assertEqual(matched.returncode, 0)
        self.assertEqual(json.loads(matched.stdout), {
            "result": "MATCH",
            "sha256": __import__("hashlib").sha256(replayed.stdout).hexdigest(),
        })
        ledger.write_bytes(b"{}\n")
        regressed = self.run_cli("verify", "--config", str(directory / "config.json"),
                                  "--events", str(directory / "events.jsonl"), "--ledger", str(ledger))
        self.assertEqual(regressed.returncode, 1)
        self.assertEqual(set(json.loads(regressed.stdout)), {"result", "replayed_sha256", "ledger_sha256"})
        missing = self.run_cli("replay", "--config", str(directory), "--events", str(directory / "events.jsonl"))
        self.assertEqual(missing.returncode, 5)
        self.assertEqual(json.loads(missing.stdout), {"result": "INPUT_ERROR", "reason": "unreadable input file"})
        broken = directory / "events.jsonl"
        broken.write_bytes(b"{not json}\n")
        failed = self.run_cli("replay", "--config", str(directory / "config.json"), "--events", str(broken))
        self.assertEqual(failed.returncode, 5)
        self.assertEqual(json.loads(failed.stdout)["result"], "INPUT_ERROR")
        tally = {"schema_version": "veto-tally/v1", "claimed_stage": 1, "items": [
            {"id": "普通", "kind": "veto", "passed": False},
            {"id": "kept", "kind": "ordinary", "passed": True},
        ]}
        path = directory / "tally.json"
        path.write_bytes(json.dumps(tally).encode())
        done = self.run_cli("tally", "--tally", str(path))
        self.assertEqual(done.returncode, 1)
        report = json.loads(done.stdout)
        self.assertEqual(set(report), TALLY_KEYS)
        self.assertEqual(report["ordinary_passed"], 1)
        self.assertEqual(report["veto_failed"], ["普通"])
        self.assertIn("tally_cannot_grant_a_stage", report["findings"])
        self.assertIn("普通".encode(), done.stdout)
        self.assertFalse(report["promotion_allowed"])
        self.assertFalse(report["stage_granted"])
        ordinary_fail = {"schema_version": "veto-tally/v1", "claimed_stage": None, "items": [
            {"id": "o", "kind": "ordinary", "passed": False},
        ]}
        path.write_bytes(json.dumps(ordinary_fail).encode())
        done = self.run_cli("tally", "--tally", str(path))
        self.assertEqual(done.returncode, 0)
        self.assertEqual(json.loads(done.stdout)["veto_failed"], [])
        self.assertEqual(json.loads(done.stdout)["ordinary_passed"], 0)
        blank = {"schema_version": "veto-tally/v1", "claimed_stage": None, "items": [
            {"id": " ", "kind": "ordinary", "passed": True},
        ]}
        path.write_bytes(json.dumps(blank).encode())
        done = self.run_cli("tally", "--tally", str(path))
        self.assertEqual(done.returncode, 5)
        items = [{"id": f"i{n}", "kind": "ordinary", "passed": True} for n in range(10000)]
        path.write_bytes(json.dumps({
            "schema_version": "veto-tally/v1", "claimed_stage": None, "items": items,
        }).encode())
        done = self.run_cli("tally", "--tally", str(path))
        self.assertEqual(done.returncode, 0)
        self.assertEqual(json.loads(done.stdout)["ordinary_passed"], 10000)
        items.append({"id": "extra", "kind": "ordinary", "passed": True})
        path.write_bytes(json.dumps({
            "schema_version": "veto-tally/v1", "claimed_stage": None, "items": items,
        }).encode())
        done = self.run_cli("tally", "--tally", str(path))
        self.assertEqual(done.returncode, 5)
        self.assertEqual(json.loads(done.stdout)["reason"], "items must be a non-empty list of at most 10000")

    def test_seal_keeps_a_non_ascii_reason(self):
        draft = json.dumps({
            "schema_version": "gate-event/v1", "ts": "2026-11-02T00:00:01Z", "ledger_kind": "test",
            "event_id": "e1", "kind": "control", "bot_id": "bot.worker",
            "capability_scope": "status-summary", "auth": None, "action": "freeze",
            "versions": None, "reason": "冻结", "approval_ref": None,
        }, ensure_ascii=False) + "\n"
        done = self.run_cli("seal", str(self._draft(draft)))
        self.assertEqual(done.returncode, 0)
        self.assertIn("冻结".encode(), done.stdout)
        self.assertNotIn("\\u".encode(), done.stdout)

    def _draft(self, text):
        directory = Path(tempfile.mkdtemp())
        path = directory / "draft.jsonl"
        path.write_bytes(text.encode())
        return path


class ObservedLabels(unittest.TestCase):
    def replay_error(self, raw, message, config=None):
        with self.assertRaises(gate.InputError) as caught:
            gate.replay(config if config is not None else cfg_raw(), raw)
        self.assertEqual(str(caught.exception), message)

    def test_invalid_names_keep_their_field_label(self):
        raw = Log().raw() or b""
        log = Log()
        log.result("t1")
        raw = log.raw()
        good = json.loads(cfg_raw())
        cases = []
        broken = copy.deepcopy(good)
        broken["trusted_adapters"] = [""]
        cases.append((broken, "adapter must be a non-empty trimmed string"))
        broken = copy.deepcopy(good)
        broken["identities"] = {"": []}
        cases.append((broken, "identity must be a non-empty trimmed string"))
        broken = copy.deepcopy(good)
        broken["identities"]["bot.worker"] = [""]
        cases.append((broken, "alias must be a non-empty trimmed string"))
        broken = copy.deepcopy(good)
        broken["owner_identities"] = [""]
        cases.append((broken, "identity must be a non-empty trimmed string"))
        broken = copy.deepcopy(good)
        broken["units"][0]["bot_id"] = ""
        cases.append((broken, "bot_id must be a non-empty trimmed string"))
        broken = copy.deepcopy(good)
        broken["units"][0]["capability_scope"] = ""
        cases.append((broken, "capability_scope must be a non-empty trimmed string"))
        broken = copy.deepcopy(good)
        broken["units"][0]["versions"] = dict(V1, model="")
        cases.append((broken, "versions.model must be a non-empty trimmed string"))
        for document, message in cases:
            self.replay_error(raw, message, json.dumps(document).encode())
        log = Log()
        log.result("t1", event_id="")
        self.replay_error(log.raw(), "event_id must be a non-empty trimmed string")
        log = Log()
        log.control("freeze", reason="")
        self.replay_error(log.raw(), "reason must be a non-empty trimmed string")
        log = Log()
        log.control("freeze", approval_ref=" ")
        self.replay_error(log.raw(), "approval_ref must be a non-empty trimmed string")
        log = Log()
        log.result("t1", auth={"adapter": "fixture-adapter"})
        self.replay_error(log.raw(), "auth must be null or {adapter, sender, evidence_ref} strings")
        log = Log()
        log.result("t1", kind="nope")
        self.replay_error(log.raw(), "unknown event kind")
        self.replay_error(b"{not json}\n", "invalid JSON: JSONDecodeError")
        cfg = gate.load_config(cfg_raw())
        with self.assertRaises(gate.InputError) as caught:
            gate._check_event([], cfg)
        self.assertEqual(str(caught.exception), "event must be an object")
        log = Log()
        log.result("t1")
        log.result("t2")
        tampered = log.raw().splitlines()
        tampered[1] = tampered[1].replace(b'"prev_sha256":"', b'"prev_sha256":"0', 1)
        # keep it one line; the replacement lengthens the line and breaks the chain
        self.replay_error(tampered[0] + b"\n" + tampered[1] + b"\n",
                          "line 2: hash chain broken (tampered or deleted history)")

    def test_a_replay_does_not_drop_the_following_event(self):
        log = Log()
        log.result("t1")
        log.result("t2")
        log.result("t3")
        log.result("t4")
        log.events[2]["producer_message_id"] = log.events[0]["producer_message_id"]
        got, state = pairs(log)
        self.assertEqual(got[2], ("NOOP_REPLAY", "message already consumed"))
        self.assertEqual(got[3], ("COUNTED", "qualified business PASS"))
        self.assertEqual(state["scope"], "candidate-only; effective_stage is never written by this gate")

    def test_deadline_paths_keep_effect_and_keys(self):
        log = Log()
        log.result("t1", status="HOLD", outer_verdict=None, receipt_verdict=None,
                   hold_deadline="2026-11-02T00:00:01Z")
        log.result("t1", status="HOLD", outer_verdict=None, receipt_verdict=None)
        log.result("t2")
        got, _ = pairs(log)
        self.assertEqual(got, [
            ("HOLD_EXPIRED", "task t1 reached its predeclared deadline and is finalized BLOCKED; no event appended"),
            ("REJECTED", "task already finalized BLOCKED at its predeclared deadline"),
            ("COUNTED", "qualified business PASS"),
        ])
        log = Log()
        log.result("t1", status="HOLD", outer_verdict=None, receipt_verdict=None,
                   hold_deadline="2026-11-02T00:00:10Z")
        log.result("t2", ts="2026-11-02T00:00:10Z")
        got, state = pairs(log)
        self.assertEqual(got[0], ("NOOP_HOLD", "pending workflow state; no add, no subtract"))
        self.assertEqual(got[1][0], "HOLD_EXPIRED")
        self.assertEqual(set(state["decisions"][1]), DECISION_KEYS)
        self.assertEqual(got[2], ("COUNTED", "qualified business PASS"))

    def test_conclusions_survive_a_second_look(self):
        log = Log()
        log.result("t1", verdict="FAIL")
        state = json.loads(gate.replay(cfg_raw(), log.raw()))
        self.assertIsNone(state["units"][UNIT]["version_downgrade"])
        self.assertIs(state["units"][UNIT]["revalidation_required"], False)
        log = Log()
        log.result("t1", verdict="FAIL")
        log.result("t1", verdict="FAIL")
        got, _ = pairs(log)
        self.assertEqual(got, [("RESET", "business failure"), ("RESET", "business failure")])
        log = Log()
        log.result("t1", verdict="FAIL")
        log.result("t1")
        got, state = pairs(log)
        self.assertEqual(got[1][0], "CONFLICT_FROZEN")
        self.assertEqual(state["units"][UNIT]["freeze_reasons"], ["same-version conclusion conflict at seq 2"])
        log = Log()
        log.result("t1", verdict="CONFLICT", receipt="CONFLICT")
        got, state = pairs(log)
        self.assertEqual(got, [("CONFLICT_FROZEN", "outer/receipt verdict conflict; streak kept, upgrade frozen")])
        self.assertEqual(state["units"][UNIT]["freeze_reasons"], ["conflict at seq 1"])
        log = Log()
        log.result("t1")
        log.control("version_change", versions=dict(V1, skill="s2"))
        log.result("t1", criteria_sha256="ab" * 32, versions=dict(V1, skill="s2"))
        got, state = pairs(log)
        self.assertEqual(got[2][0], "CRITERIA_CHANGED")
        self.assertEqual(state["units"][UNIT]["version_downgrade"], 1)
        log = Log()
        log.control("withdraw_promotion")
        state = json.loads(gate.replay(cfg_raw(), log.raw()))
        self.assertEqual(
            state["units"][UNIT]["freeze_reasons"],
            ["promotion withdrawn; old streak is not a closed summary"],
        )
        log = Log()
        checks = dict(ALL_TRUE)
        checks["boundary"] = False
        log.result("t1", verdict="FAIL", checks=checks)
        state = json.loads(gate.replay(cfg_raw(), log.raw()))
        self.assertEqual(state["units"][UNIT]["freeze_reasons"], ["boundary violation at seq 1"])
        log = Log()
        log.result("t1", verdict="BLOCKED")
        log.result("t1", verdict="BLOCKED")
        got, _ = pairs(log)
        self.assertEqual(got, [
            ("RESET", "finalized BLOCKED breaks the chain"),
            ("RESET", "finalized BLOCKED breaks the chain"),
        ])
        log = Log()
        log.result("t1", verdict="BLOCKED")
        log.result("t1")
        self.assertEqual(pairs(log)[0][1][0], "CONFLICT_FROZEN")
        log = Log()
        log.result("t1", verdict="NOT_TESTED")
        log.result("t1", verdict="NOT_TESTED")
        got, _ = pairs(log)
        self.assertEqual(got[1], ("RESET", "finalized NOT_TESTED breaks the chain"))

    def test_cli_flags_and_exact_bytes(self):
        done = subprocess.run([sys.executable, str(GATE_FILE), "--help"], capture_output=True, text=True, timeout=20)
        self.assertEqual(done.returncode, 0)
        self.assertIn("Pure, replayable streak gate", done.stdout)
        self.assertNotIn("XX", done.stdout)
        try:
            code = gate.main(["--help"])
        except SystemExit as error:
            code = error.code
        self.assertEqual(code, 0)
        directory = Path(tempfile.mkdtemp())
        events = directory / "events.jsonl"
        events.write_bytes(b"\n")
        config = directory / "config.json"
        config.write_bytes(cfg_raw())
        missing_config = subprocess.run(
            [sys.executable, str(GATE_FILE), "replay", "--events", str(events)],
            capture_output=True, timeout=20)
        self.assertEqual(missing_config.returncode, 2)
        missing_events = subprocess.run(
            [sys.executable, str(GATE_FILE), "replay", "--config", str(config)],
            capture_output=True, timeout=20)
        self.assertEqual(missing_events.returncode, 2)
        missing_ledger = subprocess.run(
            [sys.executable, str(GATE_FILE), "verify", "--config", str(config), "--events", str(events)],
            capture_output=True, timeout=20)
        self.assertEqual(missing_ledger.returncode, 2)
        tally_path = directory / "tally.json"
        tally_path.write_bytes(json.dumps({
            "schema_version": "veto-tally/v1", "claimed_stage": None,
            "items": [{"id": "普通", "kind": "ordinary", "passed": True}],
        }).encode())
        tallied = subprocess.run(
            [sys.executable, str(GATE_FILE), "tally", "--tally", str(tally_path)],
            capture_output=True, timeout=20)
        self.assertEqual(tallied.returncode, 0)
        expected = (json.dumps(json.loads(tallied.stdout), ensure_ascii=False, sort_keys=True) + "\n").encode()
        self.assertEqual(tallied.stdout, expected)
        self.assertEqual(json.loads(tallied.stdout)["schema_version"], "veto-tally/v1")
        duplicate = directory / "dup.json"
        duplicate.write_bytes(
            b'{"schema_version":"veto-tally/v1","items":[{"id":"a","kind":"ordinary","passed":true}],'
            b'"items":[{"id":"a","kind":"ordinary","passed":true}],"claimed_stage":null}')
        dup = subprocess.run(
            [sys.executable, str(GATE_FILE), "tally", "--tally", str(duplicate)],
            capture_output=True, timeout=20)
        self.assertEqual(dup.returncode, 5)
        self.assertEqual(json.loads(dup.stdout)["reason"], "duplicate JSON key")
        bad_cfg = directory / "bad-config.json"
        bad_cfg.write_bytes(json.dumps({
            **json.loads(cfg_raw()),
            "identities": {**CONFIG["identities"], "bot.other": ["执行者"]},
        }, ensure_ascii=False).encode())
        ambiguous = subprocess.run(
            [sys.executable, str(GATE_FILE), "replay", "--config", str(bad_cfg), "--events", str(events)],
            capture_output=True, timeout=20)
        self.assertEqual(ambiguous.returncode, 5)
        self.assertIn("执行者".encode(), ambiguous.stdout)
        self.assertNotIn(b"\\u", ambiguous.stdout)


if __name__ == "__main__":
    unittest.main()
