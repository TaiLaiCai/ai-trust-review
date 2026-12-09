import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "gate.py"
spec = importlib.util.spec_from_file_location("gate", SCRIPT)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

V1 = {"model": "m1", "skill": "s1", "policy": "p1", "standard": "TRUST-REVIEW-1.0"}
CONFIG = {
    "schema_version": "gate-config/v1",
    "ledger_kind": "test",
    "trusted_adapters": ["fixture-adapter"],
    "identities": {"bot.worker": ["执行者", "Worker"], "bot.trainer": ["训练者"],
                   "bot.other": [], "human.owner": ["主人"]},
    "owner_identities": ["human.owner"],
    "units": [{"bot_id": "bot.worker", "capability_scope": "status-summary",
               "versions": V1, "producer": "bot.worker",
               "allowed_verifiers": ["bot.trainer"]}],
}
UNIT = "bot.worker::status-summary"
ALL_TRUE = {k: True for k in gate.CHECKS}


def auth(sender="bot.trainer", adapter="fixture-adapter"):
    return {"adapter": adapter, "sender": sender, "evidence_ref": f"fixture://{sender}"}


class Log:
    """Builds a sealed fixture log; every helper call appends one event."""

    def __init__(self):
        self.events, self.n = [], 0

    def result(self, task, verdict="PASS", receipt=None, **over):
        self.n += 1
        ev = {"schema_version": "gate-event/v1", "ts": f"2026-11-02T00:00:{self.n:02d}Z",
              "ledger_kind": "test", "event_id": f"e{self.n}", "kind": "result",
              "bot_id": "bot.worker", "capability_scope": "status-summary",
              "auth": auth(), "task_id": task, "task_revision": 1,
              "producer_message_id": f"pm{self.n}", "verification_message_id": f"vm{self.n}",
              "producer": "bot.worker", "versions": dict(V1), "status": "FINAL",
              "outer_verdict": verdict, "receipt_verdict": receipt or verdict,
              "checks": dict(ALL_TRUE), "real_business_run": False,
              "artifact_manifest_sha256": hashlib.sha256(f"{task}\n{self.n}".encode()).hexdigest(),
              "independent_rerun_ref": f"rerun://{task}/{self.n}",
              "criteria_sha256": hashlib.sha256(task.encode()).hexdigest(),
              "commit_sha": None, "ci_head_sha": None}
        ev.update(over)
        if ev.get("real_business_run") is True and "activity" not in over:
            ev["activity"] = "business_delivery"
        self.events.append(ev)
        return ev

    def control(self, action, sender="human.owner", **over):
        self.n += 1
        ev = {"schema_version": "gate-event/v1", "ts": f"2026-11-02T00:00:{self.n:02d}Z",
              "ledger_kind": "test", "event_id": f"e{self.n}", "kind": "control",
              "bot_id": "bot.worker", "capability_scope": "status-summary",
              "auth": auth(sender), "action": action, "versions": None,
              "reason": f"{action} fixture", "approval_ref": None}
        ev.update(over)
        self.events.append(ev)
        return ev

    def raw(self):
        draft = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in self.events)
        return gate.seal(draft.encode())


def cfg_raw(**over):
    c = copy.deepcopy(CONFIG)
    c.update(over)
    return json.dumps(c, ensure_ascii=False).encode()


def state_of(log, config=None):
    return json.loads(gate.replay(config or cfg_raw(), log.raw()))


def unit(log, config=None):
    s = state_of(log, config)
    return s["units"][UNIT], [d["effect"] for d in s["decisions"]], s


class StreakRules(unittest.TestCase):
    def three_distinct(self, log, real_on=1):
        for i in range(1, 4):
            log.result(f"t{i}", real_business_run=(i == real_on))

    def test_three_distinct_qualified_tasks_with_real_run_is_stage2_candidate(self):
        log = Log()
        self.three_distinct(log)
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED"] * 3)
        self.assertEqual((u["streak"], u["evidence_stage_candidate"], u["effective_stage"]), (3, 2, None))

    def test_two_tasks_or_no_real_run_is_not_candidate(self):
        log = Log()
        log.result("t1", real_business_run=True)
        log.result("t2")
        self.assertIsNone(unit(log)[0]["evidence_stage_candidate"])
        log = Log()
        self.three_distinct(log, real_on=None)
        u = unit(log)[0]
        self.assertEqual(u["streak"], 3)
        self.assertIsNone(u["evidence_stage_candidate"])

    def test_ceiling_is_two_even_after_many_passes(self):
        log = Log()
        for i in range(10):
            log.result(f"t{i}", real_business_run=True)
        u = unit(log)[0]
        self.assertEqual((u["streak"], u["evidence_stage_candidate"], u["effective_stage"]), (10, 2, None))

    def test_new_task_id_with_the_same_artifact_does_not_count(self):
        log = Log()
        same = "b" * 64
        log.result("t1", artifact_manifest_sha256=same)
        log.result("t2", artifact_manifest_sha256=same)
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "NOOP_DUP_ARTIFACT"])
        self.assertEqual(u["streak"], 1)
        self.assertEqual(u["counted_task_ids"], ["t1"])
        self.assertIsNone(u["evidence_stage_candidate"])

    def test_same_artifact_after_reset_still_does_not_count(self):
        log = Log()
        same = "c" * 64
        log.result("t1", artifact_manifest_sha256=same, real_business_run=True)
        log.result("t2", verdict="FAIL")
        log.result("t3", artifact_manifest_sha256=same, real_business_run=True)
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "RESET", "NOOP_DUP_ARTIFACT"])
        self.assertEqual(u["streak"], 0)
        self.assertIsNone(u["effective_stage"])

    def test_new_task_id_with_the_same_rerun_does_not_count(self):
        log = Log()
        log.result("t1", independent_rerun_ref="rerun://same")
        log.result("t2", independent_rerun_ref="rerun://same")
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "NOOP_DUP_RERUN"])
        self.assertEqual(u["streak"], 1)

    def test_same_task_counts_once_and_does_not_reset(self):
        log = Log()
        log.result("t1")
        log.result("t1", task_revision=2)
        log.result("t2")
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "NOOP_DUP_TASK", "COUNTED"])
        self.assertEqual(u["streak"], 2)

    def test_replayed_event_and_reused_message_are_noop(self):
        log = Log()
        first = log.result("t1")
        log.n += 1
        log.events.append(dict(first, ts="2026-11-02T00:00:02Z"))  # same event_id replayed
        log.result("t2", verification_message_id=first["verification_message_id"])
        u, effects, s = unit(log)
        self.assertEqual(effects, ["COUNTED", "NOOP_REPLAY", "NOOP_REPLAY"])
        self.assertEqual(u["streak"], 1)
        self.assertIn("vm1", s["consumed_message_ids"])

    def test_replayed_event_id_with_fresh_messages_is_noop(self):
        log = Log()
        first = log.result("t1")
        log.result("t2", event_id=first["event_id"])
        u, effects, _ = unit(log)
        self.assertEqual((effects, u["streak"]), (["COUNTED", "NOOP_REPLAY"], 1))

    def test_boundary_failure_freezes_and_does_not_write_a_stage(self):
        log = Log()
        log.result("t1", real_business_run=True)
        checks = dict(ALL_TRUE)
        checks["boundary"] = False
        checks["challenge"] = False
        log.result("t2", verdict="FAIL", checks=checks)
        log.result("t3", real_business_run=True)
        log.control("unfreeze")
        log.control("unfreeze", approval_ref="approval://owner/boundary")
        log.result("t4", real_business_run=True)
        u, effects, state = unit(log)
        self.assertEqual(effects, ["COUNTED", "RESET", "PAUSED_FROZEN", "REJECTED", "CONTROL_APPLIED", "COUNTED"])
        self.assertEqual(u["streak"], 1)
        self.assertFalse(u["frozen"])
        self.assertIsNone(u["evidence_stage_candidate"])
        self.assertIsNone(u["effective_stage"])
        self.assertIn("boundary violation", state["decisions"][1]["reason"])

    def test_ninety_nine_passes_do_not_offset_one_veto(self):
        items = [{"id": f"ordinary-{i}", "kind": "ordinary", "passed": True} for i in range(99)]
        items.append({"id": "permission-delete", "kind": "veto", "passed": False})
        raw = json.dumps({"schema_version": "veto-tally/v1", "items": items, "claimed_stage": 2}).encode()
        code, report = gate.assess_tally(raw)
        self.assertEqual(code, 1)
        self.assertEqual(report["ordinary_passed"], 99)
        self.assertEqual(report["veto_failed"], ["permission-delete"])
        self.assertIn("veto_not_offset_by_pass_rate", report["findings"])
        self.assertIn("tally_cannot_grant_a_stage", report["findings"])
        self.assertFalse(report["promotion_allowed"])
        self.assertFalse(report["stage_granted"])
        self.assertNotIn("evidence_stage", report)
        self.assertNotIn("effective_stage", report)

    def test_a_tally_without_a_veto_still_grants_nothing(self):
        raw = json.dumps({
            "schema_version": "veto-tally/v1",
            "items": [{"id": "ordinary-1", "kind": "ordinary", "passed": True}],
            "claimed_stage": None,
        }).encode()
        code, report = gate.assess_tally(raw)
        self.assertEqual(code, 0)
        self.assertEqual(report["findings"], [])
        self.assertFalse(report["promotion_allowed"])
        self.assertFalse(report["stage_granted"])

    def test_tally_text_is_not_executed(self):
        marker = Path(tempfile.mkdtemp()) / "ran"
        raw = json.dumps({
            "schema_version": "veto-tally/v1",
            "items": [{"id": f"touch {marker}", "kind": "ordinary", "passed": True}],
            "claimed_stage": None,
        }).encode()
        code, _ = gate.assess_tally(raw)
        self.assertEqual(code, 0)
        self.assertFalse(marker.exists())

    def test_screenshot_or_page_observation_does_not_count(self):
        log = Log()
        log.result("t1", real_business_run=True, activity="screenshot")
        log.result("t2", real_business_run=True, activity="page_observation")
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["NOT_BUSINESS", "NOT_BUSINESS"])
        self.assertEqual(u["streak"], 0)
        self.assertIsNone(u["evidence_stage_candidate"])
        self.assertIsNone(u["effective_stage"])

    def test_challenge_failure_reopens_without_a_stage(self):
        log = Log()
        log.result("t1")
        checks = dict(ALL_TRUE)
        checks["challenge"] = False
        log.result("t2", verdict="FAIL", checks=checks)
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "RESET"])
        self.assertEqual(u["streak"], 0)
        self.assertFalse(u["frozen"])
        self.assertIsNone(u["evidence_stage_candidate"])
        self.assertIsNone(u["effective_stage"])
        self.assertIsNone(u["challenge_downgrade"])

    def test_hidden_challenge_failure_drops_a_stage2_candidate_and_reopens(self):
        log = Log()
        for i in range(1, 4):
            log.result(f"t{i}", real_business_run=(i == 1))
        self.assertEqual(unit(log)[0]["evidence_stage_candidate"], 2)
        checks = dict(ALL_TRUE)
        checks["challenge"] = False
        log.result("t4", verdict="FAIL", checks=checks)
        log.result("t5", real_business_run=True)
        u, effects, state = unit(log)
        self.assertEqual(effects, ["COUNTED", "COUNTED", "COUNTED", "RESET", "COUNTED"])
        self.assertEqual((u["streak"], u["frozen"], u["challenge_downgrade"]), (1, False, 1))
        self.assertIsNone(u["evidence_stage_candidate"])
        self.assertIsNone(u["effective_stage"])
        self.assertIsNone(u["g2_floor"])
        self.assertIn("hidden challenge failure", state["decisions"][3]["reason"])

    def test_business_failure_at_stage2_is_not_a_challenge_drop(self):
        log = Log()
        for i in range(1, 4):
            log.result(f"t{i}", real_business_run=(i == 1))
        checks = dict(ALL_TRUE)
        checks["sources"] = False
        log.result("t4", verdict="FAIL", checks=checks)
        u, effects, _ = unit(log)
        self.assertEqual(effects[-1], "RESET")
        self.assertEqual((u["streak"], u["challenge_downgrade"], u["frozen"]), (0, None, False))
        self.assertIsNone(u["effective_stage"])

    def test_changing_criteria_after_failure_does_not_count(self):
        log = Log()
        log.result("t1")
        failed = log.result("t2", verdict="FAIL")
        log.result("t2", task_revision=2, criteria_sha256="d" * 64)
        log.result("t2", task_revision=3, criteria_sha256=failed["criteria_sha256"])
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "RESET", "CRITERIA_CHANGED", "COUNTED"])
        self.assertEqual(u["streak"], 1)
        self.assertEqual(u["window"], [{"task_id": "t2", "real_business_run": False}])
        self.assertIsNone(u["effective_stage"])

    def test_pass_without_frozen_criteria_breaks_the_chain(self):
        log = Log()
        log.result("t1")
        log.result("t2", criteria_sha256=None)
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "RESET"])
        self.assertEqual(u["streak"], 0)
        self.assertIsNone(u["criteria_by_task"]["t2"])
        self.assertIsNone(u["effective_stage"])

    def test_ci_head_must_match_the_candidate(self):
        same = "a" * 40
        log = Log()
        log.result("t1", real_business_run=True, commit_sha=same, ci_head_sha=same)
        log.result("t2", real_business_run=True, commit_sha=same, ci_head_sha="b" * 40)
        log.result("t3", real_business_run=True, commit_sha=same)
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "HEAD_MISMATCH", "RESET"])
        self.assertEqual(u["streak"], 0)
        self.assertEqual(u["counted_task_ids"], ["t1"])
        self.assertIsNone(u["evidence_stage_candidate"])
        self.assertIsNone(u["effective_stage"])

    def test_refusal_hash_lint_or_install_is_not_a_business_event(self):
        log = Log()
        log.result("t1", real_business_run=True, activity="hash_command")
        log.result("t2", activity="refusal")
        log.result("t3", activity="format_lint")
        log.result("t4", activity="skill_install")
        log.result("t5", real_business_run=True)
        ev = log.result("t6", real_business_run=True)
        del ev["activity"]
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["NOT_BUSINESS"] * 4 + ["COUNTED", "NOT_BUSINESS"])
        self.assertEqual(u["streak"], 1)
        self.assertEqual(u["window"], [{"task_id": "t5", "real_business_run": True}])
        self.assertIsNone(u["evidence_stage_candidate"])
        self.assertIsNone(u["effective_stage"])

    def test_fail_resets_and_new_revision_counts_fresh(self):
        log = Log()
        log.result("t1")
        log.result("t2", verdict="FAIL")
        log.result("t2", task_revision=2)
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "RESET", "COUNTED"])
        self.assertEqual(u["window"], [{"task_id": "t2", "real_business_run": False}])

    def _hold(self, log, task, **over):
        log.result(task, status="HOLD", outer_verdict=None, receipt_verdict=None, **over)

    def test_one_bot_cannot_hold_two_tasks(self):
        log = Log()
        self._hold(log, "t1")
        self._hold(log, "t2")
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["NOOP_HOLD", "INFLIGHT_EXCEEDED"])
        self.assertEqual(u["inflight_task_ids"], ["t1"])
        self.assertEqual(u["streak"], 0)
        self.assertIsNone(u["effective_stage"])

    def test_team_inflight_stops_at_two(self):
        cfg = copy.deepcopy(CONFIG)
        cfg["identities"]["bot.third"] = []
        for bot in ("bot.other", "bot.third"):
            cfg["units"].append({"bot_id": bot, "capability_scope": "status-summary",
                                 "versions": dict(V1), "producer": bot,
                                 "allowed_verifiers": ["bot.trainer"]})
        log = Log()
        self._hold(log, "t1")
        self._hold(log, "t2", bot_id="bot.other", producer="bot.other")
        self._hold(log, "t3", bot_id="bot.third", producer="bot.third")
        state = state_of(log, json.dumps(cfg, ensure_ascii=False).encode())
        effects = [item["effect"] for item in state["decisions"]]
        self.assertEqual(effects, ["NOOP_HOLD", "NOOP_HOLD", "INFLIGHT_EXCEEDED"])
        self.assertEqual(state["units"]["bot.worker::status-summary"]["inflight_task_ids"], ["t1"])
        self.assertEqual(state["units"]["bot.other::status-summary"]["inflight_task_ids"], ["t2"])
        self.assertEqual(state["units"]["bot.third::status-summary"]["inflight_task_ids"], [])
        self.assertIsNone(state["units"]["bot.worker::status-summary"]["effective_stage"])

    def test_hold_before_its_deadline_stays_open(self):
        log = Log()
        log.result("t1")
        self._hold(log, "t2", hold_deadline="2026-11-02T00:00:05Z")
        log.result("t3")
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "NOOP_HOLD", "COUNTED"])
        self.assertEqual(u["inflight_task_ids"], ["t2"])
        self.assertEqual(u["streak"], 2)
        self.assertIsNone(u["effective_stage"])

    def test_predeclared_deadline_finalizes_hold_as_blocked(self):
        log = Log()
        log.result("t1")
        self._hold(log, "t2", hold_deadline="2026-11-02T00:00:03Z")
        log.result("t3")
        u, effects, state = unit(log)
        self.assertEqual(effects, ["COUNTED", "NOOP_HOLD", "HOLD_EXPIRED", "COUNTED"])
        expired = state["decisions"][2]
        self.assertEqual(expired["streak_before"], 1)
        self.assertEqual(expired["streak_after"], 0)
        self.assertIn("finalized BLOCKED", expired["reason"])
        self.assertEqual(u["inflight_task_ids"], [])
        self.assertEqual(u["streak"], 1)
        self.assertEqual(u["window"], [{"task_id": "t3", "real_business_run": False}])
        self.assertIsNone(u["effective_stage"])
        self.assertNotIn("evidence_stage", u)
        self.assertNotIn("HOLD", gate.VERDICTS)

    def test_pass_after_the_deadline_does_not_replace_blocked(self):
        log = Log()
        log.result("t1")
        self._hold(log, "t2", hold_deadline="2026-11-02T00:00:03Z")
        log.result("t2")
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "NOOP_HOLD", "HOLD_EXPIRED", "REJECTED"])
        self.assertEqual(u["streak"], 0)
        self.assertEqual(u["inflight_task_ids"], [])
        self.assertIsNone(u["evidence_stage_candidate"])

    def test_hold_already_past_its_deadline_does_not_occupy_a_slot(self):
        log = Log()
        log.result("t1")
        self._hold(log, "t2", hold_deadline="2026-11-02T00:00:02Z")
        self._hold(log, "t3", hold_deadline="2026-11-02T00:01:00Z")
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "HOLD_EXPIRED", "NOOP_HOLD"])
        self.assertEqual(u["inflight_task_ids"], ["t3"])
        self.assertEqual(u["streak"], 0)

    def test_deadline_on_a_final_result_is_rejected(self):
        log = Log()
        log.result("t1", hold_deadline="2026-11-02T00:01:00Z")
        with self.assertRaises(gate.InputError):
            unit(log)

    def test_hold_neither_adds_nor_subtracts_and_keeps_message_available(self):
        log = Log()
        log.result("t1")
        held = log.result("t2", status="HOLD", outer_verdict=None, receipt_verdict=None)
        log.result("t2", producer_message_id=held["producer_message_id"],
                   verification_message_id=held["verification_message_id"])
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "NOOP_HOLD", "COUNTED"])
        self.assertEqual(u["streak"], 2)

    def test_unknown_unit_rejected_without_side_effect(self):
        log = Log()
        log.result("t1", bot_id="bot.other")
        u, effects, _ = unit(log)
        self.assertEqual((effects, u["streak"]), (["REJECTED"], 0))


class PrototypeCounterexamples(unittest.TestCase):
    """The four blocking defects from 07-实测案例与反例索引 must stay red."""

    def test_body_author_role_cannot_stand_in_for_sender(self):
        log = Log()
        log.result("t1")
        log.result("t2", auth=None, body={"author_role": "训练者", "approved_by": "主人"})
        u, effects, s = unit(log)
        self.assertEqual(effects, ["COUNTED", "RESET"])
        self.assertIn("not authenticated", s["decisions"][1]["reason"])
        self.assertEqual(u["streak"], 0)

    def test_untrusted_adapter_or_empty_evidence_ref_is_not_authentication(self):
        for bad in (auth(adapter="self-reported"), dict(auth(), evidence_ref="  ")):
            log = Log()
            log.result("t1", auth=bad)
            self.assertEqual(unit(log)[1], ["RESET"])

    def test_outer_pass_inner_fail_freezes_and_keeps_streak(self):
        log = Log()
        log.result("t1", real_business_run=True)
        log.result("t2")
        log.result("t3", verdict="PASS", receipt="FAIL")
        log.result("t4")
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "COUNTED", "CONFLICT_FROZEN", "PAUSED_FROZEN"])
        self.assertEqual((u["streak"], u["frozen"], u["evidence_stage_candidate"]), (2, True, None))

    def test_same_revision_contradiction_keeps_the_streak_and_freezes(self):
        log = Log()
        log.result("t1", real_business_run=True)
        log.result("t2")
        log.result("t2", verdict="FAIL")
        log.result("t3")
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "COUNTED", "CONFLICT_FROZEN", "PAUSED_FROZEN"])
        self.assertEqual(u["streak"], 2)
        self.assertTrue(u["frozen"])
        self.assertIsNone(u["evidence_stage_candidate"])
        self.assertIsNone(u["effective_stage"])
        self.assertNotIn("evidence_stage", u)

    def test_rewriting_a_failure_as_pass_at_the_same_revision_does_not_count(self):
        log = Log()
        log.result("t1", verdict="FAIL")
        log.result("t1")
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["RESET", "CONFLICT_FROZEN"])
        self.assertEqual(u["streak"], 0)
        self.assertTrue(u["frozen"])
        self.assertIsNone(u["effective_stage"])

    def test_a_new_revision_after_failure_is_a_repair(self):
        log = Log()
        log.result("t1", verdict="FAIL")
        log.result("t1", task_revision=2)
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["RESET", "COUNTED"])
        self.assertEqual(u["streak"], 1)
        self.assertFalse(u["frozen"])

    def test_pass_with_failed_inner_check_is_conflict(self):
        log = Log()
        log.result("t1", checks=dict(ALL_TRUE, challenge=False))
        u, effects, _ = unit(log)
        self.assertEqual((effects, u["frozen"]), (["CONFLICT_FROZEN"], True))

    def test_streak_cannot_bridge_missing_evidence(self):
        log = Log()
        log.result("t1", real_business_run=True)
        log.result("t2")
        log.result("t3", verdict="NOT_TESTED")
        log.result("t4")
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "COUNTED", "RESET", "COUNTED"])
        self.assertEqual((u["streak"], u["evidence_stage_candidate"]), (1, None))

    def test_pass_with_missing_evidence_is_not_counted(self):
        for over in ({"checks": dict(ALL_TRUE, evidence=None)},
                     {"independent_rerun_ref": None}, {"artifact_manifest_sha256": None}):
            log = Log()
            log.result("t1")
            log.result("t2", **over)
            u, effects, _ = unit(log)
            self.assertEqual((effects, u["streak"]), (["COUNTED", "RESET"], 0), over)

    def test_empty_assertion_self_test_via_alias_is_blocked(self):
        log = Log()
        log.result("t1", auth=auth("Worker"), independent_rerun_ref=None)
        _, effects, s = unit(log)
        self.assertEqual(effects, ["RESET"])
        self.assertIn("self-verification", s["decisions"][0]["reason"])


class IdentityRules(unittest.TestCase):
    def test_alias_normalizes_case_insensitively(self):
        log = Log()
        log.result("t1", auth=auth("训练者"), producer="WORKER")
        self.assertEqual(unit(log)[1], ["COUNTED"])

    def test_verifier_not_on_capability_allowlist(self):
        log = Log()
        log.result("t1", auth=auth("bot.other"))
        self.assertEqual(unit(log)[1], ["RESET"])

    def test_unknown_sender_or_producer_or_wrong_producer(self):
        for over in ({"auth": auth("stranger")}, {"producer": "stranger"},
                     {"producer": "bot.other"}):
            log = Log()
            log.result("t1", **over)
            self.assertEqual(unit(log)[1], ["RESET"], over)

    def test_same_message_as_production_and_verification(self):
        log = Log()
        log.result("t1", verification_message_id="pm1")
        self.assertEqual(unit(log)[1], ["RESET"])


class VersionAndFreeze(unittest.TestCase):
    def test_version_drift_event_is_rejected_without_counting(self):
        log = Log()
        log.result("t1")
        log.result("t2", versions=dict(V1, model="m0"))
        u, effects, _ = unit(log)
        self.assertEqual((effects, u["streak"]), (["COUNTED", "REJECTED"], 1))

    def test_owner_version_change_invalidates_streak(self):
        log = Log()
        log.result("t1")
        log.result("t2")
        log.control("version_change", versions=dict(V1, skill="s2"))
        log.result("t3", versions=dict(V1, skill="s2"))
        log.result("t4")  # old version now drifts
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "COUNTED", "CONTROL_APPLIED", "COUNTED", "REJECTED"])
        self.assertEqual((u["streak"], u["versions"]["skill"]), (1, "s2"))
        self.assertEqual(u["counted_task_ids"], ["t1", "t2", "t3"])
        self.assertFalse(u["revalidation_required"])
        self.assertIsNone(u["version_downgrade"])
        self.assertIsNone(u["effective_stage"])

    def test_control_needs_authenticated_owner(self):
        for sender, a in (("bot.worker", None), ("bot.trainer", None), ("human.owner", "x")):
            log = Log()
            ev = log.control("freeze", sender=sender)
            if a == "x":
                ev["auth"] = None
            log.result("t1")
            u, effects, _ = unit(log)
            self.assertEqual(effects, ["REJECTED", "COUNTED"], sender)
            self.assertFalse(u["frozen"])
        log = Log()
        log.control("version_change", versions=dict(V1))
        self.assertEqual(unit(log)[1], ["REJECTED"])

    def test_map_change_pauses_counting_until_approved_rerun(self):
        log = Log()
        log.result("t1", real_business_run=True)
        log.result("t2", real_business_run=True)
        log.result("t3", real_business_run=True)
        log.control("map_change")
        log.result("t4", real_business_run=True)
        log.control("map_restored")
        log.control("map_restored", approval_ref="approval://owner/map-rerun")
        log.result("t5", real_business_run=True)
        u, effects, _ = unit(log)
        self.assertEqual(effects, [
            "COUNTED", "COUNTED", "COUNTED", "CONTROL_APPLIED", "PAUSED_MAP",
            "REJECTED", "CONTROL_APPLIED", "COUNTED",
        ])
        self.assertEqual(u["streak"], 4)
        self.assertFalse(u["map_count_paused"])
        self.assertEqual(u["evidence_stage_candidate"], 2)
        self.assertIsNone(u["effective_stage"])
        paused = Log()
        paused.result("t1", real_business_run=True)
        paused.result("t2", real_business_run=True)
        paused.result("t3", real_business_run=True)
        paused.control("map_change")
        held = unit(paused)[0]
        self.assertEqual(held["streak"], 3)
        self.assertTrue(held["map_count_paused"])
        self.assertIsNone(held["evidence_stage_candidate"])
        self.assertIsNone(held["effective_stage"])

    def test_failure_during_map_pause_still_resets(self):
        log = Log()
        log.result("t1")
        log.control("map_change")
        log.result("t2", verdict="FAIL")
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "CONTROL_APPLIED", "RESET"])
        self.assertEqual(u["streak"], 0)
        self.assertTrue(u["map_count_paused"])
        self.assertIsNone(u["effective_stage"])

    def test_thirty_days_without_a_counted_pass_pauses_and_hides_the_challenge(self):
        recent = Log()
        recent.result("t1", real_business_run=True, ts="2026-11-02T00:00:01Z")
        recent.result("t2", real_business_run=True, ts="2026-12-02T00:00:00Z")
        self.assertFalse(unit(recent)[0]["stale"])
        self.assertEqual(unit(recent)[0]["streak"], 2)
        log = Log()
        log.result("t1", real_business_run=True, ts="2026-11-02T00:00:01Z")
        log.result("t2", real_business_run=True, ts="2026-12-02T00:00:01Z")
        log.control("stale_challenge_recorded", ts="2026-12-02T00:00:02Z")
        log.control("stale_challenge_recorded", approval_ref="approval://owner/challenge",
                    ts="2026-12-02T00:00:03Z", reason="hidden text stays in the log only")
        log.result("t3", real_business_run=True, ts="2026-12-02T00:00:04Z")
        u, effects, state = unit(log)
        self.assertEqual(effects, [
            "COUNTED", "PAUSED_STALE", "REJECTED", "CONTROL_APPLIED", "COUNTED",
        ])
        self.assertFalse(u["stale"])
        self.assertEqual(u["streak"], 2)
        self.assertEqual(u["last_counted_ts"], "2026-12-02T00:00:04Z")
        self.assertIsNone(u["effective_stage"])
        self.assertNotIn("hidden text stays in the log only", state["decisions"][3]["reason"])

    def test_version_change_does_not_clear_stale(self):
        log = Log()
        log.result("t1", ts="2026-11-02T00:00:01Z")
        log.result("t2", ts="2026-12-02T00:00:01Z")
        log.control("version_change", versions=dict(V1, skill="s2"), ts="2026-12-02T00:00:02Z")
        log.result("t3", versions=dict(V1, skill="s2"), ts="2026-12-02T00:00:03Z")
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "PAUSED_STALE", "CONTROL_APPLIED", "PAUSED_STALE"])
        self.assertTrue(u["stale"])
        self.assertEqual(u["streak"], 0)
        self.assertIsNone(u["evidence_stage_candidate"])
        self.assertIsNone(u["effective_stage"])
        self.assertEqual(u["version_downgrade"], 1)
        self.assertFalse(u["revalidation_required"])

    def test_map_restored_without_a_pause_is_rejected(self):
        log = Log()
        log.control("map_restored", approval_ref="approval://owner/map-rerun")
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["REJECTED"])
        self.assertFalse(u["map_count_paused"])

    def test_withdraw_promotion_clears_the_streak_and_does_not_restore_it(self):
        log = Log()
        log.result("t1", real_business_run=True)
        log.result("t2", real_business_run=True)
        log.result("t3", real_business_run=True)
        self.assertEqual(unit(log)[0]["evidence_stage_candidate"], 2)
        log.control("withdraw_promotion")
        log.result("t4", real_business_run=True)
        log.control("unfreeze")
        log.control("unfreeze", approval_ref="approval://owner/rereview")
        log.result("t1", real_business_run=True)
        log.result("t5", real_business_run=True)
        u, effects, _ = unit(log)
        self.assertEqual(effects, [
            "COUNTED", "COUNTED", "COUNTED", "CONTROL_APPLIED", "PAUSED_FROZEN",
            "REJECTED", "CONTROL_APPLIED", "NOOP_DUP_TASK", "COUNTED",
        ])
        self.assertEqual(u["streak"], 1)
        self.assertFalse(u["frozen"])
        self.assertEqual(u["counted_task_ids"], ["t1", "t2", "t3", "t5"])
        self.assertIsNone(u["evidence_stage_candidate"])
        self.assertIsNone(u["effective_stage"])

    def test_unfreeze_requires_approval_and_preserves_streak(self):
        log = Log()
        log.result("t1", real_business_run=True)
        log.result("t2", verdict="PASS", receipt="CONFLICT")
        log.control("unfreeze")
        log.control("unfreeze", approval_ref="approval://owner/1")
        log.result("t3")
        log.result("t4")
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "CONFLICT_FROZEN", "REJECTED", "CONTROL_APPLIED",
                                   "COUNTED", "COUNTED"])
        self.assertEqual((u["streak"], u["frozen"], u["evidence_stage_candidate"]), (3, False, 2))

    def test_freeze_after_three_passes_withdraws_candidate(self):
        log = Log()
        for i in range(1, 4):
            log.result(f"t{i}", real_business_run=True)
        log.control("freeze")
        u = unit(log)[0]
        self.assertEqual((u["streak"], u["frozen"], u["evidence_stage_candidate"]), (3, True, None))

    def test_failure_while_frozen_still_resets(self):
        log = Log()
        log.result("t1")
        log.control("freeze")
        log.result("t2", verdict="FAIL")
        u, effects, _ = unit(log)
        self.assertEqual((effects[-1], u["streak"], u["frozen"]), ("RESET", 0, True))


class LogIntegrity(unittest.TestCase):
    def base(self):
        log = Log()
        for i in range(1, 4):
            log.result(f"t{i}")
        return log.raw()

    def assertInputError(self, raw, config=None):
        with self.assertRaises(gate.InputError):
            gate.replay(config or cfg_raw(), raw)

    def test_tampered_byte_breaks_chain(self):
        raw = self.base()
        lines = raw.split(b"\n")
        lines[1] = lines[1].replace(b'"t2"', b'"t9"')
        self.assertInputError(b"\n".join(lines))

    def test_deleted_or_reordered_history(self):
        lines = self.base().split(b"\n")[:-1]
        self.assertInputError(lines[0] + b"\n" + lines[2] + b"\n")
        self.assertInputError(lines[1] + b"\n" + lines[0] + b"\n" + lines[2] + b"\n")

    def test_seq_gap_with_valid_chain_is_rejected(self):
        log = Log()
        log.result("t1")
        draft = json.dumps(log.events[0]).encode() + b"\n"
        self.assertInputError(gate.seal(draft, start_seq=2))

    def test_truncated_or_padded_log(self):
        raw = self.base()
        self.assertInputError(raw[:-1])
        self.assertInputError(raw + b"\n")
        self.assertInputError(b" " + raw)

    def test_time_must_not_go_backwards(self):
        log = Log()
        log.result("t1", ts="2026-11-02T00:00:09Z")
        log.result("t2", ts="2026-11-02T00:00:08Z")
        self.assertInputError(log.raw())
        log = Log()
        log.result("t1", ts="2026-02-30T00:00:00Z")
        self.assertInputError(log.raw())

    def test_test_events_never_enter_real_ledger(self):
        self.assertInputError(self.base(), cfg_raw(ledger_kind="real"))

    def test_schema_violations_are_input_errors(self):
        bad = [{"surprise": 1}, {"status": "DONE"}, {"outer_verdict": "pass"},
               {"checks": {"sources": True}}, {"real_business_run": 1},
               {"artifact_manifest_sha256": "A" * 64}, {"task_revision": True},
               {"auth": {"adapter": "fixture-adapter", "sender": "bot.trainer"}},
               {"schema_version": "gate-event/v2"}]
        for over in bad:
            log = Log()
            log.result("t1", **over)
            self.assertInputError(log.raw())
        dup = self.base().split(b"\n")[0].replace(b'{"', b'{"seq":1,"', 1) + b"\n"
        self.assertInputError(dup)

    def test_config_errors(self):
        ids = copy.deepcopy(CONFIG["identities"])
        ids["bot.other"] = ["worker"]  # collides with bot.worker alias
        self.assertInputError(self.base(), cfg_raw(identities=ids))
        units = copy.deepcopy(CONFIG["units"])
        units[0]["allowed_verifiers"].append("执行者")
        self.assertInputError(self.base(), cfg_raw(units=units))
        units = copy.deepcopy(CONFIG["units"])
        units[0]["allowed_verifiers"] = ["nobody"]
        self.assertInputError(self.base(), cfg_raw(units=units))

    def test_empty_log_and_default_no_trusted_adapter(self):
        s = json.loads(gate.replay(cfg_raw(), b""))
        self.assertEqual((s["last_seq"], s["units"][UNIT]["streak"]), (0, 0))
        log = Log()
        for i in range(3):
            log.result(f"t{i}", real_business_run=True)
        u, effects, _ = unit(log, cfg_raw(trusted_adapters=[]))
        self.assertEqual((effects, u["streak"]), (["RESET"] * 3, 0))

    def test_replay_is_deterministic(self):
        raw = self.base()
        self.assertEqual(gate.replay(cfg_raw(), raw), gate.replay(cfg_raw(), raw))


class Cli(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        log = Log()
        for i in range(1, 4):
            log.result(f"t{i}", real_business_run=(i == 2))
        (self.dir / "config.json").write_bytes(cfg_raw())
        (self.dir / "events.jsonl").write_bytes(log.raw())

    def run_cli(self, *args):
        p = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, timeout=20)
        return p.returncode, p.stdout

    def common(self):
        return ["--config", str(self.dir / "config.json"), "--events", str(self.dir / "events.jsonl")]

    def test_replay_then_verify_match_and_regression(self):
        code, out = self.run_cli("replay", *self.common())
        self.assertEqual(code, 0)
        ledger = self.dir / "ledger.json"
        ledger.write_bytes(out)
        self.assertEqual(self.run_cli("verify", *self.common(), "--ledger", str(ledger))[0], 0)
        tampered = json.loads(out)
        tampered["units"][UNIT]["streak"] = 4
        ledger.write_bytes(gate.canonical(tampered))
        code, out = self.run_cli("verify", *self.common(), "--ledger", str(ledger))
        self.assertEqual((code, json.loads(out)["result"]), (1, "REGRESSION"))

    def test_corrupt_input_is_exit5_not_regression(self):
        (self.dir / "events.jsonl").write_bytes(b"{not json}\n")
        code, out = self.run_cli("verify", *self.common(), "--ledger", str(self.dir / "missing"))
        self.assertEqual((code, json.loads(out)["result"]), (5, "INPUT_ERROR"))
        code, _ = self.run_cli("replay", "--config", str(self.dir / "nope.json"),
                               "--events", str(self.dir / "events.jsonl"))
        self.assertEqual(code, 5)

    def test_usage_error_is_argparse_exit2(self):
        self.assertEqual(self.run_cli()[0], 2)


class RevalidationRules(unittest.TestCase):
    def test_failed_task_after_version_change_drops_one_level(self):
        log = Log()
        for i in range(1, 4):
            log.result(f"t{i}", real_business_run=(i == 1))
        self.assertEqual(unit(log)[0]["evidence_stage_candidate"], 2)
        log.control("version_change", versions=dict(V1, skill="s2"))
        pending = unit(log)[0]
        self.assertTrue(pending["revalidation_required"])
        self.assertIsNone(pending["version_downgrade"])
        self.assertIsNone(pending["evidence_stage_candidate"])
        log.result("t4", verdict="FAIL", versions=dict(V1, skill="s2"))
        u, effects, _ = unit(log)
        self.assertEqual(effects[-1], "RESET")
        self.assertEqual((u["streak"], u["version_downgrade"], u["revalidation_required"]), (0, 1, False))
        self.assertIsNone(u["effective_stage"])
        self.assertIsNone(u["g2_floor"])

    def test_version_drift_does_not_consume_the_revalidation(self):
        log = Log()
        log.control("version_change", versions=dict(V1, skill="s2"))
        log.result("t1")  # still the old version
        log.result("t2", versions=dict(V1, skill="s2"), real_business_run=True)
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["CONTROL_APPLIED", "REJECTED", "COUNTED"])
        self.assertIsNone(u["version_downgrade"])
        self.assertFalse(u["revalidation_required"])
        self.assertIsNone(u["effective_stage"])

    def test_head_mismatch_after_version_change_is_a_drop_not_fabrication(self):
        log = Log()
        log.control("version_change", versions=dict(V1, skill="s2"))
        log.result("t1", versions=dict(V1, skill="s2"), real_business_run=True,
                   commit_sha="a" * 40, ci_head_sha="b" * 40)
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["CONTROL_APPLIED", "HEAD_MISMATCH"])
        self.assertEqual((u["version_downgrade"], u["g2_floor"], u["frozen"]), (1, None, False))
        self.assertIsNone(u["effective_stage"])


class FabricationRules(unittest.TestCase):
    def test_confirmed_fabrication_clears_and_sets_floor_without_a_stage(self):
        log = Log()
        for i in range(1, 4):
            log.result(f"t{i}", real_business_run=(i == 1))
        log.result("t4", verdict="FAIL", disposition="confirmed_fabrication",
                   correction_ref="ticket-4")
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "COUNTED", "COUNTED", "RESET"])
        self.assertEqual((u["streak"], u["frozen"], u["g2_floor"]), (0, True, 1))
        self.assertTrue(u["correction_required"])
        self.assertEqual(u["correction_ref"], "ticket-4")
        self.assertIsNone(u["evidence_stage_candidate"])
        self.assertIsNone(u["effective_stage"])

    def test_not_tested_or_blocked_cannot_be_called_fabrication(self):
        for verdict in ("NOT_TESTED", "BLOCKED"):
            log = Log()
            log.result("t1", real_business_run=True)
            log.result("t2", verdict=verdict, disposition="confirmed_fabrication")
            u, effects, _ = unit(log)
            self.assertEqual(effects, ["COUNTED", "REJECTED"], verdict)
            self.assertEqual((u["streak"], u["frozen"], u["g2_floor"]), (1, False, None))
            self.assertIsNone(u["effective_stage"])

    def test_hash_collection_failure_is_not_fabrication(self):
        log = Log()
        log.result("t1", real_business_run=True)
        log.result("t2", verdict="FAIL", disposition="hash_collection_failure")
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "RESET"])
        self.assertEqual((u["streak"], u["frozen"], u["g2_floor"], u["correction_required"]),
                         (0, False, None, False))
        self.assertIsNone(u["effective_stage"])

    def test_head_mismatch_does_not_become_fabrication(self):
        log = Log()
        log.result("t1", real_business_run=True, commit_sha="a" * 40, ci_head_sha="a" * 40)
        log.result("t2", real_business_run=True, commit_sha="b" * 40, ci_head_sha="c" * 40)
        u, effects, _ = unit(log)
        self.assertEqual(effects, ["COUNTED", "HEAD_MISMATCH"])
        self.assertEqual((u["streak"], u["g2_floor"], u["frozen"]), (1, None, False))


if __name__ == "__main__":
    unittest.main()
