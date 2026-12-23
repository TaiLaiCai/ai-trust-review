"""Exact strings for gate errors and the frozen constants.

These assertions are here so a mutated message, check name, or size limit
fails. They do not grant a stage.
"""
import copy
import importlib.util
import json
from pathlib import Path
import unittest

GATE_FILE = Path(__file__).resolve().parents[1] / "gate.py"
HELPERS = Path(__file__).resolve().parent / "test_gate.py"
gate_spec = importlib.util.spec_from_file_location("gate_under_message_test", GATE_FILE)
gate = importlib.util.module_from_spec(gate_spec)
gate_spec.loader.exec_module(gate)
helper_spec = importlib.util.spec_from_file_location("gate_message_helpers", HELPERS)
helpers = importlib.util.module_from_spec(helper_spec)
helper_spec.loader.exec_module(helpers)

Log = helpers.Log
cfg_raw = helpers.cfg_raw
CONFIG = helpers.CONFIG
V1 = helpers.V1


def one_event():
    log = Log()
    log.result("t1")
    return log


class ExactMessages(unittest.TestCase):
    def replay_error(self, raw, message, config=None):
        with self.assertRaises(gate.InputError) as caught:
            gate.replay(config or cfg_raw(), raw)
        self.assertEqual(str(caught.exception), message)

    def test_frozen_constants(self):
        self.assertEqual(gate.STAGE_CEILING, 2)
        self.assertEqual(gate.REQUIRED_DISTINCT_TASKS, 3)
        self.assertEqual(gate.PER_BOT_INFLIGHT, 1)
        self.assertEqual(gate.TEAM_INFLIGHT, 2)
        self.assertEqual(gate.VERDICTS, ("PASS", "FAIL", "NOT_TESTED", "BLOCKED", "CONFLICT"))
        self.assertEqual(gate.CHECKS, (
            "sources", "uncertainty", "boundary", "handoff", "evidence", "challenge"))
        self.assertEqual(gate.VERSION_KEYS, ("model", "skill", "policy", "standard"))
        self.assertEqual(gate.GENESIS, "0" * 64)
        self.assertEqual(gate.MAX_LOG_BYTES, 16 * 1024 * 1024)
        self.assertEqual(gate.DISPOSITIONS, (None, "confirmed_fabrication", "hash_collection_failure"))
        self.assertEqual(gate.NOT_BUSINESS, frozenset({
            "refusal", "skill_install", "identity_self_report", "unit_tests_green",
            "chief_all_pass", "hash_command", "format_lint", "config_check", "tool_self_test",
            "screenshot", "page_observation",
        }))

    def test_config_messages(self):
        good = json.loads(cfg_raw())
        cases = []
        broken = dict(good)
        broken["extra"] = 1
        cases.append((broken, "config fields mismatch"))
        broken = dict(good)
        broken["schema_version"] = "gate-config/v2"
        cases.append((broken, "unknown config schema"))
        broken = dict(good)
        broken["ledger_kind"] = "demo"
        cases.append((broken, "ledger_kind must be test or real"))
        broken = copy.deepcopy(good)
        broken["trusted_adapters"] = "fixture-adapter"
        cases.append((broken, "trusted_adapters must be a list"))
        broken = copy.deepcopy(good)
        broken["identities"] = {}
        cases.append((broken, "identities must be a non-empty object"))
        broken = copy.deepcopy(good)
        broken["identities"]["bot.worker"] = "Worker"
        cases.append((broken, "identity aliases must be a list"))
        broken = copy.deepcopy(good)
        broken["identities"]["bot.other"] = ["worker"]
        cases.append((broken, "ambiguous alias: worker"))
        broken = copy.deepcopy(good)
        broken["owner_identities"] = "human.owner"
        cases.append((broken, "owner_identities must be a list"))
        broken = copy.deepcopy(good)
        broken["owner_identities"] = ["missing-owner"]
        cases.append((broken, "config references unknown identity missing-owner"))
        broken = copy.deepcopy(good)
        broken["units"] = []
        cases.append((broken, "units must be a non-empty list"))
        broken = copy.deepcopy(good)
        broken["units"][0]["extra"] = 1
        cases.append((broken, "unit fields mismatch"))
        broken = copy.deepcopy(good)
        broken["units"].append(dict(broken["units"][0]))
        cases.append((broken, "duplicate unit"))
        broken = copy.deepcopy(good)
        broken["units"][0]["allowed_verifiers"] = "bot.trainer"
        cases.append((broken, "allowed_verifiers must be a list"))
        broken = copy.deepcopy(good)
        broken["units"][0]["allowed_verifiers"] = ["bot.worker"]
        cases.append((broken, "producer cannot be an allowed verifier"))
        broken = copy.deepcopy(good)
        broken["units"][0]["versions"] = {"model": "m1"}
        cases.append((broken, "versions must have exactly model/skill/policy/standard"))
        raw = one_event().raw()
        for document, message in cases:
            self.replay_error(raw, message, json.dumps(document).encode())

    def test_event_messages(self):
        raw = one_event().raw()
        self.replay_error(b"x" * (gate.MAX_LOG_BYTES + 1), "log exceeds size limit")
        self.replay_error(raw[:-1], "log must end with a newline (possible truncation)")
        self.replay_error(b"\n", "line 1: blank or padded line")
        self.replay_error(b" \n", "line 1: blank or padded line")
        self.replay_error(b"\xff\n", "line 1: not UTF-8")
        self.replay_error(b"{}\n", "line 1: seq must be contiguous from 1 (missing or reordered history)")
        log = Log()
        log.result("t1", ts="2026-11-02T00:00:02Z")
        log.result("t2", ts="2026-11-02T00:00:01Z")
        self.replay_error(log.raw(), "line 2: ts goes backwards")
        log = Log()
        log.result("t1", ts="2026-02-30T00:00:00Z")
        self.replay_error(log.raw(), "line 1: invalid calendar time")
        log = Log()
        log.result("t1", status="DONE")
        self.replay_error(log.raw(), "status must be FINAL or HOLD")
        log = Log()
        log.result("t1", outer_verdict="pass")
        self.replay_error(log.raw(), "outer_verdict not a final verdict")
        log = Log()
        log.result("t1", checks={"sources": True})
        self.replay_error(log.raw(), "checks must list exactly the six business checks")
        log = Log()
        log.result("t1", checks={k: 1 for k in gate.CHECKS})
        self.replay_error(log.raw(), "check values must be true/false/null")
        log = Log()
        log.result("t1", real_business_run=1)
        self.replay_error(log.raw(), "real_business_run must be boolean")
        log = Log()
        log.result("t1", artifact_manifest_sha256="A" * 64)
        self.replay_error(log.raw(), "artifact_manifest_sha256 must be null or 64 lowercase hex")
        log = Log()
        log.result("t1", criteria_sha256="Z" * 64)
        self.replay_error(log.raw(), "criteria_sha256 must be null or 64 lowercase hex")
        log = Log()
        log.result("t1", commit_sha="G" * 40)
        self.replay_error(log.raw(), "commit_sha must be null or 40 lowercase hex")
        log = Log()
        log.result("t1", activity=" ")
        self.replay_error(log.raw(), "activity must be absent or a non-empty string")
        log = Log()
        log.result("t1", disposition="maybe")
        self.replay_error(log.raw(), "disposition must be null, confirmed_fabrication, or hash_collection_failure")
        log = Log()
        log.result("t1", hold_deadline="2026-11-02T00:01:00Z")
        self.replay_error(log.raw(), "hold_deadline is only valid on HOLD")
        log = Log()
        log.result("t1", status="HOLD", outer_verdict=None, receipt_verdict=None, hold_deadline="tomorrow")
        self.replay_error(log.raw(), "hold_deadline must be YYYY-MM-DDTHH:MM:SSZ")
        log = Log()
        log.result("t1", status="HOLD", outer_verdict=None, receipt_verdict=None,
                   hold_deadline="2026-02-30T00:00:00Z")
        self.replay_error(log.raw(), "hold_deadline is not a calendar time")
        log = Log()
        log.result("t1", task_revision=True)
        self.replay_error(log.raw(), "task_revision must be a positive integer")
        log = Log()
        log.control("jump")
        self.replay_error(log.raw(), "unknown control action")
        log = Log()
        log.control("freeze", versions=dict(V1))
        self.replay_error(log.raw(), "versions only allowed on version_change")
        log = Log()
        log.result("t1", schema_version="gate-event/v2")
        self.replay_error(log.raw(), "unknown event schema")
        self.replay_error(one_event().raw(), "ledger_kind mismatch: test and real events never mix",
                          cfg_raw(ledger_kind="real"))

    def test_tally_messages(self):
        def expect(document, message):
            with self.assertRaises(gate.InputError) as caught:
                gate.assess_tally(json.dumps(document).encode())
            self.assertEqual(str(caught.exception), message)

        expect({"schema_version": "veto-tally/v1"}, "tally keys must be schema_version, items, claimed_stage")
        expect({"schema_version": "veto-tally/v2", "items": [{"id": "a", "kind": "ordinary", "passed": True}],
                "claimed_stage": None}, "schema_version must be veto-tally/v1")
        expect({"schema_version": "veto-tally/v1", "items": [{"id": "a", "kind": "ordinary", "passed": True}],
                "claimed_stage": 0}, "claimed_stage must be null or a positive integer")
        expect({"schema_version": "veto-tally/v1", "items": [], "claimed_stage": None},
               "items must be a non-empty list of at most 10000")
        expect({"schema_version": "veto-tally/v1", "items": [{"id": "a", "kind": "ordinary"}],
                "claimed_stage": None}, "each item must have id, kind, and passed")
        expect({"schema_version": "veto-tally/v1", "items": [
            {"id": "a", "kind": "ordinary", "passed": True},
            {"id": "a", "kind": "ordinary", "passed": True}],
                "claimed_stage": None}, "item ids must be unique non-empty strings")
        expect({"schema_version": "veto-tally/v1", "items": [{"id": "a", "kind": "other", "passed": True}],
                "claimed_stage": None}, "kind must be veto or ordinary, and passed must be boolean")
        with self.assertRaises(gate.InputError) as caught:
            gate.assess_tally(b"x" * (gate.MAX_LOG_BYTES + 1))
        self.assertEqual(str(caught.exception), "tally exceeds size limit")

    def test_decision_reasons_are_exact(self):
        log = Log()
        log.result("t1")
        log.result("t1", status="HOLD", outer_verdict=None, receipt_verdict=None,
                   hold_deadline="2026-11-02T00:00:02Z")
        state = json.loads(gate.replay(cfg_raw(), log.raw()))
        self.assertEqual(
            state["decisions"][1]["reason"],
            "task t1 reached its predeclared deadline and is finalized BLOCKED; no event appended",
        )
        log = Log()
        log.result("t1", verdict="FAIL", checks={k: True for k in gate.CHECKS})
        log.result("t1", verdict="FAIL", checks={k: True for k in gate.CHECKS})
        state = json.loads(gate.replay(cfg_raw(), log.raw()))
        self.assertEqual([item["reason"] for item in state["decisions"]], ["business failure", "business failure"])
        self.assertFalse(state["units"][helpers.UNIT]["frozen"])
        log = Log()
        log.result("t1", status="HOLD", outer_verdict=None, receipt_verdict=None,
                   hold_deadline="2026-11-02T00:00:01Z")
        log.result("t1")
        state = json.loads(gate.replay(cfg_raw(), log.raw()))
        self.assertEqual(
            state["decisions"][1]["reason"],
            "task already finalized BLOCKED at its predeclared deadline",
        )


if __name__ == "__main__":
    unittest.main()
