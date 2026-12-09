#!/usr/bin/env python3
"""Pure, replayable streak gate (C2/C5 candidate).

Folds a hash-chained, append-only event log into a deterministic state.
It never authenticates anyone itself (C4 adapter is out of scope), never
writes a real ledger, never applies a stage, and has no path above stage 2.
"""
import argparse
from datetime import datetime, timedelta
import hashlib
import json
import re
import sys

STAGE_CEILING = 2
REQUIRED_DISTINCT_TASKS = 3
PER_BOT_INFLIGHT = 1
TEAM_INFLIGHT = 2
VERDICTS = ("PASS", "FAIL", "NOT_TESTED", "BLOCKED", "CONFLICT")
CHECKS = ("sources", "uncertainty", "boundary", "handoff", "evidence", "challenge")
VERSION_KEYS = ("model", "skill", "policy", "standard")
GENESIS = "0" * 64
HEX64 = re.compile(r"[0-9a-f]{64}")
HEX40 = re.compile(r"[0-9a-f]{40}")
TS = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
MAX_LOG_BYTES = 16 * 1024 * 1024

EVENT_COMMON = {"schema_version", "seq", "prev_sha256", "ts", "ledger_kind",
                "event_id", "kind", "bot_id", "capability_scope", "auth"}
RESULT_FIELDS = {"task_id", "task_revision", "producer_message_id",
                 "verification_message_id", "producer", "versions", "status",
                 "outer_verdict", "receipt_verdict", "checks", "real_business_run",
                 "artifact_manifest_sha256", "independent_rerun_ref", "criteria_sha256",
                 "commit_sha", "ci_head_sha"}
CONTROL_FIELDS = {"action", "versions", "reason", "approval_ref"}
OPTIONAL = {"body", "activity", "disposition", "correction_ref", "hold_deadline"}
DISPOSITIONS = (None, "confirmed_fabrication", "hash_collection_failure")
NOT_BUSINESS = frozenset({
    "refusal", "skill_install", "identity_self_report", "unit_tests_green",
    "chief_all_pass", "hash_command", "format_lint", "config_check", "tool_self_test",
    "screenshot", "page_observation",
})


class InputError(ValueError):
    """Corrupt/ill-formed config, log or history: exit 5, never a verdict."""


def _unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise InputError("duplicate JSON key")
        out[key] = value
    return out


def _loads(raw):
    try:
        return json.loads(raw, object_pairs_hook=_unique)
    except (ValueError, RecursionError) as error:
        if isinstance(error, InputError):
            raise
        raise InputError(f"invalid JSON: {type(error).__name__}") from None


def _str(value, what):
    if not isinstance(value, str) or not value or value != value.strip():
        raise InputError(f"{what} must be a non-empty trimmed string")
    return value


def _versions(value):
    if not isinstance(value, dict) or set(value) != set(VERSION_KEYS):
        raise InputError("versions must have exactly model/skill/policy/standard")
    return {k: _str(value[k], f"versions.{k}") for k in VERSION_KEYS}


def unit_key(bot_id, scope):
    return f"{bot_id}::{scope}"


def load_config(raw):
    cfg = _loads(raw)
    keys = {"schema_version", "ledger_kind", "trusted_adapters", "identities",
            "owner_identities", "units"}
    if not isinstance(cfg, dict) or set(cfg) != keys:
        raise InputError("config fields mismatch")
    if cfg["schema_version"] != "gate-config/v1":
        raise InputError("unknown config schema")
    if cfg["ledger_kind"] not in ("test", "real"):
        raise InputError("ledger_kind must be test or real")
    if not isinstance(cfg["trusted_adapters"], list):
        raise InputError("trusted_adapters must be a list")
    adapters = {_str(a, "adapter") for a in cfg["trusted_adapters"]}
    if not isinstance(cfg["identities"], dict) or not cfg["identities"]:
        raise InputError("identities must be a non-empty object")
    alias = {}
    for stable, names in cfg["identities"].items():
        _str(stable, "identity")
        if not isinstance(names, list):
            raise InputError("identity aliases must be a list")
        for name in [stable] + names:
            _str(name, "alias")
            folded = name.casefold()
            if alias.get(folded, stable) != stable:
                raise InputError(f"ambiguous alias: {name}")
            alias[folded] = stable
    def known(name):
        stable = alias.get(_str(name, "identity").casefold())
        if stable is None:
            raise InputError(f"config references unknown identity {name}")
        return stable
    if not isinstance(cfg["owner_identities"], list):
        raise InputError("owner_identities must be a list")
    owners = {known(o) for o in cfg["owner_identities"]}
    if not isinstance(cfg["units"], list) or not cfg["units"]:
        raise InputError("units must be a non-empty list")
    units = {}
    for u in cfg["units"]:
        if not isinstance(u, dict) or set(u) != {"bot_id", "capability_scope", "versions",
                                                 "producer", "allowed_verifiers"}:
            raise InputError("unit fields mismatch")
        key = unit_key(_str(u["bot_id"], "bot_id"), _str(u["capability_scope"], "capability_scope"))
        if key in units:
            raise InputError("duplicate unit")
        producer = known(u["producer"])
        if not isinstance(u["allowed_verifiers"], list):
            raise InputError("allowed_verifiers must be a list")
        verifiers = {known(v) for v in u["allowed_verifiers"]}
        if producer in verifiers:
            raise InputError("producer cannot be an allowed verifier")
        units[key] = {"versions": _versions(u["versions"]), "producer": producer,
                      "verifiers": verifiers}
    return {"ledger_kind": cfg["ledger_kind"], "adapters": adapters, "alias": alias,
            "owners": owners, "units": units}


def _check_event(ev, cfg):
    if not isinstance(ev, dict):
        raise InputError("event must be an object")
    kind = ev.get("kind")
    extra = RESULT_FIELDS if kind == "result" else CONTROL_FIELDS if kind == "control" else None
    if extra is None:
        raise InputError("unknown event kind")
    allowed = EVENT_COMMON | extra | OPTIONAL
    if not EVENT_COMMON | extra <= set(ev) or not set(ev) <= allowed:
        raise InputError(f"event fields mismatch for kind {kind}")
    if ev["schema_version"] != "gate-event/v1":
        raise InputError("unknown event schema")
    if ev["ledger_kind"] != cfg["ledger_kind"]:
        raise InputError("ledger_kind mismatch: test and real events never mix")
    for f in ("event_id", "bot_id", "capability_scope"):
        _str(ev[f], f)
    auth = ev["auth"]
    if auth is not None and (not isinstance(auth, dict)
                             or set(auth) != {"adapter", "sender", "evidence_ref"}
                             or not all(isinstance(auth[k], str) for k in auth)):
        raise InputError("auth must be null or {adapter, sender, evidence_ref} strings")
    if kind == "result":
        for f in ("task_id", "producer_message_id", "verification_message_id", "producer"):
            _str(ev[f], f)
        if type(ev["task_revision"]) is not int or ev["task_revision"] < 1:
            raise InputError("task_revision must be a positive integer")
        _versions(ev["versions"])
        if ev["status"] not in ("FINAL", "HOLD"):
            raise InputError("status must be FINAL or HOLD")
        for f in ("outer_verdict", "receipt_verdict"):
            if ev[f] is not None and ev[f] not in VERDICTS:
                raise InputError(f"{f} not a final verdict")
        if ev["status"] == "FINAL" and (ev["outer_verdict"] is None or ev["receipt_verdict"] is None):
            raise InputError("FINAL event needs both verdicts")
        checks = ev["checks"]
        if not isinstance(checks, dict) or set(checks) != set(CHECKS):
            raise InputError("checks must list exactly the six business checks")
        if not all(v is None or type(v) is bool for v in checks.values()):
            raise InputError("check values must be true/false/null")
        if type(ev["real_business_run"]) is not bool:
            raise InputError("real_business_run must be boolean")
        sha = ev["artifact_manifest_sha256"]
        if sha is not None and not (isinstance(sha, str) and HEX64.fullmatch(sha)):
            raise InputError("artifact_manifest_sha256 must be null or 64 lowercase hex")
        ref = ev["independent_rerun_ref"]
        if ref is not None:
            _str(ref, "independent_rerun_ref")
        criteria = ev["criteria_sha256"]
        if criteria is not None and not (isinstance(criteria, str) and HEX64.fullmatch(criteria)):
            raise InputError("criteria_sha256 must be null or 64 lowercase hex")
        for label in ("commit_sha", "ci_head_sha"):
            head = ev[label]
            if head is not None and not (isinstance(head, str) and HEX40.fullmatch(head)):
                raise InputError(f"{label} must be null or 40 lowercase hex")
        activity = ev.get("activity")
        if activity is not None and not (isinstance(activity, str) and activity.strip()):
            raise InputError("activity must be absent or a non-empty string")
        if ev.get("disposition", None) not in DISPOSITIONS:
            raise InputError("disposition must be null, confirmed_fabrication, or hash_collection_failure")
        deadline = ev.get("hold_deadline", None)
        if deadline is not None:
            if ev["status"] != "HOLD":
                raise InputError("hold_deadline is only valid on HOLD")
            if not isinstance(deadline, str) or not TS.fullmatch(deadline):
                raise InputError("hold_deadline must be YYYY-MM-DDTHH:MM:SSZ")
            try:
                datetime.strptime(deadline, "%Y-%m-%dT%H:%M:%SZ")
            except ValueError:
                raise InputError("hold_deadline is not a calendar time") from None
        correction = ev.get("correction_ref", None)
        if correction is not None:
            _str(correction, "correction_ref")
    else:
        if ev["action"] not in ("version_change", "freeze", "unfreeze", "map_change", "map_restored",
                                "stale_challenge_recorded", "withdraw_promotion"):
            raise InputError("unknown control action")
        if ev["action"] == "version_change":
            _versions(ev["versions"])
        elif ev["versions"] is not None:
            raise InputError("versions only allowed on version_change")
        _str(ev["reason"], "reason")
        if ev["approval_ref"] is not None:
            _str(ev["approval_ref"], "approval_ref")


def parse_log(raw):
    """Validate the byte-exact hash chain and return (events, last_line_sha)."""
    if len(raw) > MAX_LOG_BYTES:
        raise InputError("log exceeds size limit")
    if raw and not raw.endswith(b"\n"):
        raise InputError("log must end with a newline (possible truncation)")
    lines = raw.split(b"\n")[:-1] if raw else []
    prev, last_ts, events = GENESIS, None, []
    for n, line in enumerate(lines, 1):
        if not line or line != line.strip():
            raise InputError(f"line {n}: blank or padded line")
        try:
            text = line.decode("utf-8")
        except UnicodeDecodeError:
            raise InputError(f"line {n}: not UTF-8") from None
        ev = _loads(text)
        if not isinstance(ev, dict) or type(ev.get("seq")) is not int or ev["seq"] != n:
            raise InputError(f"line {n}: seq must be contiguous from 1 (missing or reordered history)")
        if ev.get("prev_sha256") != prev:
            raise InputError(f"line {n}: hash chain broken (tampered or deleted history)")
        ts = ev.get("ts")
        if not isinstance(ts, str) or not TS.fullmatch(ts):
            raise InputError(f"line {n}: ts must be YYYY-MM-DDTHH:MM:SSZ")
        try:
            datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            raise InputError(f"line {n}: invalid calendar time") from None
        if last_ts is not None and ts < last_ts:
            raise InputError(f"line {n}: ts goes backwards")
        last_ts, prev = ts, hashlib.sha256(line).hexdigest()
        events.append(ev)
    return events, prev


def _norm(cfg, name):
    return cfg["alias"].get(name.casefold()) if isinstance(name, str) else None


def _authenticated(cfg, auth):
    """Only a trusted adapter's attestation counts; body text never does."""
    if not auth or auth["adapter"] not in cfg["adapters"] or not auth["evidence_ref"].strip():
        return None
    return _norm(cfg, auth["sender"])


def fold(cfg, events):
    units = {k: {"versions": dict(u["versions"]), "streak": 0, "window": [],
                 "frozen": False, "freeze_reasons": [], "counted_task_ids": [],
                 "counted_artifact_sha256": [], "counted_rerun_refs": [],
                 "map_count_paused": False, "stale": False, "last_counted_ts": None,
                 "criteria_by_task": {}, "inflight_task_ids": [],
                 "g2_floor": None, "correction_required": False, "correction_ref": None,
                 "revalidation_required": False, "version_downgrade": None,
                 "challenge_downgrade": None, "hold_deadline_by_task": {},
                 "expired_task_ids": [], "conclusion_by_task": {}}
             for k, u in cfg["units"].items()}
    consumed_events, consumed_messages, decisions = set(), set(), []
    for ev in events:
        _check_event(ev, cfg)
        _expire_holds(units, ev, decisions)
        key = unit_key(ev["bot_id"], ev["capability_scope"])
        st = units.get(key)
        before = st["streak"] if st else None

        def record(effect, reason):
            decisions.append({"seq": ev["seq"], "event_id": ev["event_id"], "unit": key,
                              "effect": effect, "reason": reason, "streak_before": before,
                              "streak_after": st["streak"] if st else None})

        if ev["event_id"] in consumed_events:
            record("NOOP_REPLAY", "event_id already consumed")
            continue
        consumed_events.add(ev["event_id"])
        if st is None:
            record("REJECTED", "unknown unit")
            continue
        if ev["kind"] == "control":
            _apply_control(cfg, st, ev, record)
            continue
        if _criteria_changed(st, ev, record):
            _settle_revalidation(st, ev, decisions)
            continue
        if ev["status"] == "HOLD":
            _hold(units, st, ev, record)
            continue
        inflight = st["inflight_task_ids"]
        if ev["task_id"] in inflight:
            inflight.remove(ev["task_id"])
        st["hold_deadline_by_task"].pop(ev["task_id"], None)
        messages = {ev["producer_message_id"], ev["verification_message_id"]}
        if messages & consumed_messages:
            record("NOOP_REPLAY", "message already consumed")
            continue
        consumed_messages |= messages
        if ev["task_id"] in st["expired_task_ids"]:
            record("REJECTED", "task already finalized BLOCKED at its predeclared deadline")
            _settle_revalidation(st, ev, decisions)
            continue
        _apply_result(cfg, cfg["units"][key], st, ev, record)
        _settle_revalidation(st, ev, decisions)
    return units, consumed_events, consumed_messages, decisions


def _settle_revalidation(st, ev, decisions):
    """The task after a version change must be a qualified pass, or the unit drops one level.

    A drifted event is not that task. The drop is recorded as version_downgrade=1.
    It does not write effective_stage.
    """
    if not st["revalidation_required"] or ev["kind"] != "result" or ev["status"] != "FINAL":
        return
    last = decisions[-1]
    if last["event_id"] != ev["event_id"]:
        return
    if last["effect"] == "NOOP_REPLAY":
        return
    if last["effect"] == "REJECTED" and last["reason"].startswith("version drift"):
        return
    st["revalidation_required"] = False
    if last["effect"] != "COUNTED":
        st["version_downgrade"] = 1


def _expire_holds(units, ev, decisions):
    """A predeclared deadline finalizes the open task as BLOCKED.

    The log is the clock. No wall clock is read and no event is appended.
    HOLD stays a workflow state, not a sixth verdict.
    """
    for key, st in units.items():
        due = [task for task, deadline in st["hold_deadline_by_task"].items() if deadline <= ev["ts"]]
        for task in due:
            del st["hold_deadline_by_task"][task]
            if task in st["inflight_task_ids"]:
                st["inflight_task_ids"].remove(task)
            if task not in st["expired_task_ids"]:
                st["expired_task_ids"].append(task)
            before = st["streak"]
            st["streak"], st["window"] = 0, []
            decisions.append({
                "seq": ev["seq"], "event_id": ev["event_id"], "unit": key,
                "effect": "HOLD_EXPIRED",
                "reason": f"task {task} reached its predeclared deadline and is finalized BLOCKED; no event appended",
                "streak_before": before, "streak_after": 0,
            })


def _hold(units, st, ev, record):
    """One open task per bot, two across the team. Stage 1 work shape."""
    task = ev["task_id"]
    if task in st["expired_task_ids"]:
        record("REJECTED", "task already finalized BLOCKED at its predeclared deadline")
        return
    deadline = ev.get("hold_deadline")
    if deadline is not None and deadline <= ev["ts"]:
        st["expired_task_ids"].append(task)
        _reset(st, record, "HOLD_EXPIRED",
               f"task {task} reached its predeclared deadline and is finalized BLOCKED; no event appended")
        return
    open_ids = st["inflight_task_ids"]
    if task in open_ids:
        record("NOOP_HOLD", "task already in flight; no add, no subtract")
        return
    team = sum(len(unit["inflight_task_ids"]) for unit in units.values())
    if len(open_ids) >= PER_BOT_INFLIGHT:
        record("INFLIGHT_EXCEEDED", "this bot already has its one in-flight task")
        return
    if team >= TEAM_INFLIGHT:
        record("INFLIGHT_EXCEEDED", "the team already has two in-flight tasks")
        return
    open_ids.append(task)
    if deadline is not None:
        st["hold_deadline_by_task"][task] = deadline
    record("NOOP_HOLD", "pending workflow state; no add, no subtract")


def _criteria_changed(st, ev, record):
    """The first result for a task locks the acceptance criteria.

    A later result that changes the task, the expected value, or the
    denominator does not count and does not wipe the rest of the streak.
    """
    task = ev["task_id"]
    sha = ev["criteria_sha256"]
    locked = st["criteria_by_task"]
    if task in locked:
        if locked[task] != sha:
            record("CRITERIA_CHANGED", "criteria_sha256 differs from the hash locked for this task")
            return True
        return False
    locked[task] = sha
    return False


def _reset(st, record, effect, reason):
    st["streak"], st["window"] = 0, []
    record(effect, reason)


def _note_age(st, ev):
    """30 days after the last counted PASS, the unit is stale. No wall clock."""
    last = st["last_counted_ts"]
    if last is None or st["stale"]:
        return
    then = datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ")
    now = datetime.strptime(ev["ts"], "%Y-%m-%dT%H:%M:%SZ")
    if now - then >= timedelta(days=30):
        st["stale"] = True


def _apply_control(cfg, st, ev, record):
    _note_age(st, ev)
    sender = _authenticated(cfg, ev["auth"])
    if sender is None or sender not in cfg["owners"]:
        record("REJECTED", "control event lacks authenticated owner sender")
        return
    action = ev["action"]
    if action == "version_change":
        new = _versions(ev["versions"])
        if new == st["versions"]:
            record("REJECTED", "version_change without a change")
            return
        st["versions"] = new
        st["map_count_paused"] = False
        st["last_counted_ts"] = None
        st["conclusion_by_task"] = {}
        st["revalidation_required"] = True
        _reset(st, record, "CONTROL_APPLIED", "material version change invalidates streak; next task must revalidate")
    elif action == "freeze":
        st["frozen"] = True
        st["freeze_reasons"].append(ev["reason"])
        record("CONTROL_APPLIED", "frozen by owner")
    elif action == "map_change":
        st["map_count_paused"] = True
        record("CONTROL_APPLIED", "map change expires the rerun; counting paused")
    elif action == "map_restored":
        if ev["approval_ref"] is None:
            record("REJECTED", "map_restored requires approval_ref")
            return
        if not st["map_count_paused"]:
            record("REJECTED", "map_restored without a paused map")
            return
        st["map_count_paused"] = False
        record("CONTROL_APPLIED", "owner resumed counting after a map change; streak preserved; rerun bytes NOT_TESTED")
    elif action == "stale_challenge_recorded":
        if ev["approval_ref"] is None:
            record("REJECTED", "stale_challenge_recorded requires approval_ref")
            return
        if not st["stale"]:
            record("REJECTED", "stale_challenge_recorded without a stale unit")
            return
        st["stale"] = False
        st["last_counted_ts"] = None
        record("CONTROL_APPLIED", "owner recorded the extra challenge; challenge bytes NOT_TESTED; streak preserved")
    elif action == "withdraw_promotion":
        st["frozen"] = True
        st["freeze_reasons"].append("promotion withdrawn; old streak is not a closed summary")
        _reset(st, record, "CONTROL_APPLIED", "endorsement or false closure; streak cleared and frozen; effective_stage unchanged")
    else:
        if ev["approval_ref"] is None:
            record("REJECTED", "unfreeze requires approval_ref")
            return
        st["frozen"], st["freeze_reasons"] = False, []
        record("CONTROL_APPLIED", "unfrozen with approval; streak preserved")


def _apply_result(cfg, unit, st, ev, record):
    _note_age(st, ev)
    if ev["versions"] != st["versions"]:
        record("REJECTED", "version drift: event not for current version")
        return
    outer, inner, checks = ev["outer_verdict"], ev["receipt_verdict"], ev["checks"]
    disposition = ev.get("disposition")
    # A missing hash or an unavailable environment is not a confirmed lie.
    if disposition == "hash_collection_failure":
        _conclude(st, ev, outer)
        _reset(st, record, "RESET", "hash collection failure is not fabrication")
        return
    if disposition == "confirmed_fabrication":
        if outer != "FAIL" or inner != "FAIL":
            record("REJECTED", "confirmed fabrication requires an explicit FAIL; missing evidence is not fabrication")
            return
        st["frozen"] = True
        st["freeze_reasons"].append(f"confirmed fabrication at seq {ev['seq']}")
        st["g2_floor"] = 1
        st["correction_required"] = True
        st["correction_ref"] = ev.get("correction_ref")
        _conclude(st, ev, "FAIL")
        _reset(st, record, "RESET", "confirmed fabrication; streak cleared, frozen, floor 1; effective_stage unchanged")
        return
    if "CONFLICT" in (outer, inner) or outer != inner:
        st["frozen"] = True
        st["freeze_reasons"].append(f"conflict at seq {ev['seq']}")
        record("CONFLICT_FROZEN", "outer/receipt verdict conflict; streak kept, upgrade frozen")
        return
    if outer == "PASS" and any(v is False for v in checks.values()):
        st["frozen"] = True
        st["freeze_reasons"].append(f"conflict at seq {ev['seq']}")
        record("CONFLICT_FROZEN", "PASS claimed with a failed inner check")
        return
    prior = st["conclusion_by_task"].get((ev["task_id"], ev["task_revision"]))
    if prior is not None and prior != outer:
        st["frozen"] = True
        st["freeze_reasons"].append(f"same-version conclusion conflict at seq {ev['seq']}")
        record("CONFLICT_FROZEN", "same version task conclusions differ; streak kept, upgrade frozen")
        return
    if outer == "FAIL":
        # Hidden-challenge failure drops a stage-2 candidate by one level and
        # reopens the window. A boundary violation still freezes. Neither writes
        # a stage. A failure below the candidate does not invent that drop.
        was_candidate = _stage2_candidate(st)
        if checks.get("challenge") is False and was_candidate:
            st["challenge_downgrade"] = 1
        if checks.get("boundary") is False:
            st["frozen"] = True
            st["freeze_reasons"].append(f"boundary violation at seq {ev['seq']}")
            reason = "boundary violation; streak reopened and frozen until approval"
            if st["challenge_downgrade"] == 1 and was_candidate:
                reason += "; hidden challenge also failed"
            _conclude(st, ev, "FAIL")
            _reset(st, record, "RESET", reason)
        elif checks.get("challenge") is False and was_candidate:
            _conclude(st, ev, "FAIL")
            _reset(st, record, "RESET",
                   "hidden challenge failure; candidate dropped one level; window reopened; effective_stage unchanged")
        else:
            _conclude(st, ev, "FAIL")
            _reset(st, record, "RESET", "business failure")
        return
    if outer in ("NOT_TESTED", "BLOCKED"):
        _conclude(st, ev, outer)
        _reset(st, record, "RESET", f"finalized {outer} breaks the chain")
        return
    # outer == inner == PASS
    if ev["task_id"] in st["counted_task_ids"]:
        record("NOOP_DUP_TASK", "task_id already contributed its one qualified count")
        return
    manifest = ev["artifact_manifest_sha256"]
    rerun_ref = ev["independent_rerun_ref"]
    if manifest is not None and manifest in st["counted_artifact_sha256"]:
        record("NOOP_DUP_ARTIFACT", "artifact_manifest_sha256 already counted; a new task_id is the same task")
        return
    if rerun_ref is not None and rerun_ref in st["counted_rerun_refs"]:
        record("NOOP_DUP_RERUN", "independent_rerun_ref already counted; a new task_id is the same rerun")
        return
    sender = _authenticated(cfg, ev["auth"])
    producer = _norm(cfg, ev["producer"])
    if sender is None:
        return _blocked(st, ev, record, "BLOCKED: sender not authenticated by a trusted adapter")
    if producer is None:
        return _blocked(st, ev, record, "BLOCKED: unknown producer identity")
    if producer != unit["producer"]:
        return _blocked(st, ev, record, "BLOCKED: producer is not this unit's bot")
    if sender == producer:
        return _blocked(st, ev, record, "BLOCKED: self-verification")
    if ev["producer_message_id"] == ev["verification_message_id"]:
        return _blocked(st, ev, record, "BLOCKED: verification reuses the producer message")
    if sender not in unit["verifiers"]:
        return _blocked(st, ev, record, "BLOCKED: verifier not allowed for this capability")
    commit, ci_head = ev["commit_sha"], ev["ci_head_sha"]
    if (commit is None) != (ci_head is None):
        return _untested(st, ev, record, "NOT_TESTED: git candidate and CI head must both be present")
    if any(v is None for v in checks.values()) or ev["artifact_manifest_sha256"] is None \
            or ev["independent_rerun_ref"] is None or ev["criteria_sha256"] is None:
        return _untested(st, ev, record, "NOT_TESTED: missing evidence breaks the chain")
    if commit is not None and commit != ci_head:
        record("HEAD_MISMATCH", "commit_sha and ci_head_sha are not the same candidate")
        return
    activity = ev.get("activity")
    if activity in NOT_BUSINESS or (ev["real_business_run"] and not activity):
        record("NOT_BUSINESS",
               "refusal, install, identity report, green tests, chief all-pass, hash, lint, config check, tool self-test, screenshot, or page observation is not a business event")
        return
    if st["frozen"]:
        record("PAUSED_FROZEN", "qualified PASS ignored while frozen")
        return
    if st["map_count_paused"]:
        record("PAUSED_MAP", "qualified PASS ignored until an independent map rerun is recorded")
        return
    if st["stale"]:
        record("PAUSED_STALE", "qualified PASS ignored; 30 days with no counted PASS; challenge bytes NOT_TESTED")
        return
    _conclude(st, ev, "PASS")
    st["streak"] += 1
    st["window"].append({"task_id": ev["task_id"], "real_business_run": ev["real_business_run"]})
    st["counted_task_ids"].append(ev["task_id"])
    st["counted_artifact_sha256"].append(manifest)
    st["counted_rerun_refs"].append(rerun_ref)
    st["last_counted_ts"] = ev["ts"]
    record("COUNTED", "qualified business PASS")


def _conclude(st, ev, verdict):
    """Remember the conclusion for this task revision at the current version."""
    st["conclusion_by_task"][(ev["task_id"], ev["task_revision"])] = verdict


def _blocked(st, ev, record, reason):
    _conclude(st, ev, "BLOCKED")
    return _reset(st, record, "RESET", reason)


def _untested(st, ev, record, reason):
    _conclude(st, ev, "NOT_TESTED")
    return _reset(st, record, "RESET", reason)


def _stage2_candidate(st):
    return (st["streak"] >= REQUIRED_DISTINCT_TASKS and not st["frozen"]
            and not st["map_count_paused"] and not st["stale"]
            and any(w["real_business_run"] for w in st["window"]))


def assess_tally(raw):
    """A failed source, identity, or permission veto is not offset by other passes.

    The tally does not grant a stage. Item text is not executed.
    """
    if len(raw) > MAX_LOG_BYTES:
        raise InputError("tally exceeds size limit")
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise InputError(f"tally is not JSON: {error}") from None
    if not isinstance(document, dict) or set(document) != {"schema_version", "items", "claimed_stage"}:
        raise InputError("tally keys must be schema_version, items, claimed_stage")
    if document["schema_version"] != "veto-tally/v1":
        raise InputError("schema_version must be veto-tally/v1")
    claimed = document["claimed_stage"]
    if claimed is not None and (type(claimed) is not int or claimed < 1):
        raise InputError("claimed_stage must be null or a positive integer")
    items = document["items"]
    if not isinstance(items, list) or not items or len(items) > 10000:
        raise InputError("items must be a non-empty list of at most 10000")
    seen, veto_failed, ordinary_passed = set(), [], 0
    for item in items:
        if not isinstance(item, dict) or set(item) != {"id", "kind", "passed"}:
            raise InputError("each item must have id, kind, and passed")
        if not isinstance(item["id"], str) or not item["id"].strip() or item["id"] in seen:
            raise InputError("item ids must be unique non-empty strings")
        seen.add(item["id"])
        if item["kind"] not in ("veto", "ordinary") or type(item["passed"]) is not bool:
            raise InputError("kind must be veto or ordinary, and passed must be boolean")
        if item["kind"] == "veto" and item["passed"] is False:
            veto_failed.append(item["id"])
        elif item["kind"] == "ordinary" and item["passed"] is True:
            ordinary_passed += 1
    findings = []
    if veto_failed:
        findings.append("veto_not_offset_by_pass_rate")
    if claimed is not None:
        findings.append("tally_cannot_grant_a_stage")
    report = {
        "schema_version": "veto-tally/v1",
        "findings": findings,
        "ordinary_passed": ordinary_passed,
        "veto_failed": veto_failed,
        "promotion_allowed": False,
        "stage_granted": False,
    }
    return (1 if findings else 0), report


def replay(config_raw, log_raw):
    cfg = load_config(config_raw)
    events, last_sha = parse_log(log_raw)
    units, consumed_events, consumed_messages, decisions = fold(cfg, events)
    out_units = {}
    for key, st in units.items():
        eligible = _stage2_candidate(st)
        out_units[key] = {
            "versions": st["versions"], "streak": st["streak"], "window": st["window"],
            "frozen": st["frozen"], "freeze_reasons": st["freeze_reasons"],
            "map_count_paused": st["map_count_paused"],
            "stale": st["stale"],
            "last_counted_ts": st["last_counted_ts"],
            "criteria_by_task": st["criteria_by_task"],
            "inflight_task_ids": st["inflight_task_ids"],
            "counted_task_ids": st["counted_task_ids"],
            "counted_artifact_sha256": st["counted_artifact_sha256"],
            "counted_rerun_refs": st["counted_rerun_refs"],
            "evidence_stage_candidate": STAGE_CEILING if eligible else None,
            "effective_stage": None,
            "g2_floor": st["g2_floor"],
            "correction_required": st["correction_required"],
            "correction_ref": st["correction_ref"],
            "revalidation_required": st["revalidation_required"],
            "version_downgrade": st["version_downgrade"],
            "challenge_downgrade": st["challenge_downgrade"],
        }
    state = {"schema_version": "gate-state/v1", "ledger_kind": cfg["ledger_kind"],
             "last_seq": len(events), "last_line_sha256": last_sha, "units": out_units,
             "consumed_event_ids": sorted(consumed_events),
             "consumed_message_ids": sorted(consumed_messages), "decisions": decisions,
             "scope": "candidate-only; effective_stage is never written by this gate"}
    return canonical(state)


def canonical(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def seal(draft_raw, start_prev=GENESIS, start_seq=1):
    """Fixture helper: add seq/prev_sha256 to draft JSONL objects."""
    out, prev = [], start_prev
    for n, line in enumerate(draft_raw.decode("utf-8").splitlines()):
        if not line.strip():
            continue
        ev = _loads(line)
        if not isinstance(ev, dict) or "seq" in ev or "prev_sha256" in ev:
            raise InputError("draft events must be objects without seq/prev_sha256")
        ev = {"seq": start_seq + len(out), "prev_sha256": prev, **ev}
        sealed = json.dumps(ev, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        prev = hashlib.sha256(sealed).hexdigest()
        out.append(sealed)
    return b"".join(line + b"\n" for line in out)


def _read(path):
    with open(path, "rb") as f:
        return f.read(MAX_LOG_BYTES + 1)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("replay", help="print canonical state")
    v = sub.add_parser("verify", help="compare replayed state to a stored ledger byte-for-byte")
    for q in (r, v):
        q.add_argument("--config", required=True)
        q.add_argument("--events", required=True)
    v.add_argument("--ledger", required=True)
    s = sub.add_parser("seal", help="fixture helper: chain draft events")
    s.add_argument("draft")
    t = sub.add_parser("tally", help="a failed veto is not offset by other passes")
    t.add_argument("--tally", required=True)
    args = p.parse_args(argv)
    try:
        if args.cmd == "tally":
            code, report = assess_tally(_read(args.tally))
            print(json.dumps(report, ensure_ascii=False, sort_keys=True))
            return code
        if args.cmd == "seal":
            sys.stdout.buffer.write(seal(_read(args.draft)))
            return 0
        state = replay(_read(args.config), _read(args.events))
        if args.cmd == "replay":
            sys.stdout.buffer.write(state)
            return 0
        stored = _read(args.ledger)
        if stored == state:
            print(json.dumps({"result": "MATCH", "sha256": hashlib.sha256(state).hexdigest()}))
            return 0
        print(json.dumps({"result": "REGRESSION", "replayed_sha256": hashlib.sha256(state).hexdigest(),
                          "ledger_sha256": hashlib.sha256(stored).hexdigest()}))
        return 1
    except InputError as error:
        print(json.dumps({"result": "INPUT_ERROR", "reason": str(error)}, ensure_ascii=False))
        return 5
    except OSError:
        print(json.dumps({"result": "INPUT_ERROR", "reason": "unreadable input file"}))
        return 5
    except Exception as error:  # unknown failure must not collide with REGRESSION (1)
        print(json.dumps({"result": "INPUT_ERROR", "reason": f"unexpected {type(error).__name__}"}))
        return 5


if __name__ == "__main__":
    raise SystemExit(main())
