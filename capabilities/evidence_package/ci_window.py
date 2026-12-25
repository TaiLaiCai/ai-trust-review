#!/usr/bin/env python3
"""Fold a CI log into the seven-day health window and the flaky-test rule.

The log is the clock. Days are calendar dates in Asia/Shanghai. A day is
healthy only when it has at least one success and no failure, cancellation,
timeout, action_required, stale, or unfinished run. A missing day or an
unhealthy day ends the current streak. Red run ids stay in the report.

When every run names an event and a branch, the seven-day window counts only
the gate's own CI: push and schedule on main. A pull request is a candidate.
Its failures stay listed, a later success does not erase them, and none of
those successes is a business pass or stage-4 credit. A workflow dispatch is
neither. A log without events stays an unclassified count and does not claim
to be the gate window.

A test that changes pass/fail twice inside 14 days is flaky. A later pass of
the same commit does not erase the earlier fail. Conclusion text in the log
is not a GitHub run: runs_observed stays NOT_TESTED, window_met stays false,
and gate_window_met stays NOT_TESTED. The day count is still reported.
Seven counted days do not grant M2 or a stage. The payload is not executed.

Exit 1: the log is readable. A pasted success streak is not an observed window.
Exit 5: the log cannot be read.
"""
import argparse
import json
from datetime import datetime, timedelta
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

ZONE = "Asia/Shanghai"
SHANGHAI = ZoneInfo(ZONE)
UTC = ZoneInfo("UTC")
MAX_BYTES = 16 * 1024 * 1024
MAX_JSON_DEPTH = 64
REQUIRED_DAYS = 7
FLAKY_DAYS = 14
BAD = {"failure", "cancelled", "timed_out", "action_required", "stale"}
RUN_KEYS = {"id", "sha", "created_at", "conclusion"}
RUN_EXTRA = {"event", "head_branch", "pull_number"}
GATE_EVENTS = {"push", "schedule"}
TEST_KEYS = {"name", "sha", "created_at", "conclusion"}


class InputError(ValueError):
    """The CI log cannot be read. Exit 5."""


def _unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise InputError("duplicate JSON key")
        out[key] = value
    return out


def json_depth_exceeds(value, limit=MAX_JSON_DEPTH):
    stack = [(value, 1)]
    while stack:
        current, depth = stack.pop()
        if depth > limit:
            return True
        if isinstance(current, dict):
            for child in current.values():
                stack.append((child, depth + 1))
        elif isinstance(current, list):
            for child in current:
                stack.append((child, depth + 1))
    return False


def _loads(raw):
    if len(raw) > MAX_BYTES:
        raise InputError("log exceeds size limit")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except RecursionError:
        raise InputError("JSON nested too deeply") from None
    except (UnicodeError, json.JSONDecodeError) as error:
        raise InputError(f"log is not JSON: {type(error).__name__}") from None
    if json_depth_exceeds(value):
        raise InputError("JSON nested too deeply")
    return value


def _stamp(value):
    if not isinstance(value, str):
        raise InputError("created_at must be YYYY-MM-DDTHH:MM:SSZ")
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise InputError("created_at must be YYYY-MM-DDTHH:MM:SSZ") from None
    return parsed.replace(tzinfo=UTC)


def _sha(value):
    if not isinstance(value, str) or len(value) != 40 or any(ch not in "0123456789abcdef" for ch in value):
        raise InputError("sha must be 40 lowercase hex")
    return value


def _day(stamp):
    return stamp.astimezone(SHANGHAI).date()


def _runs(items):
    if not isinstance(items, list) or not items or len(items) > 10000:
        raise InputError("runs must be a non-empty list of at most 10000")
    seen, rows = set(), []
    classified = None
    for item in items:
        if not isinstance(item, dict) or not RUN_KEYS <= set(item) <= RUN_KEYS | RUN_EXTRA:
            raise InputError("each run must have id, sha, created_at, and conclusion")
        named = "event" in item or "head_branch" in item or "pull_number" in item
        if classified is None:
            classified = named
        elif classified != named:
            raise InputError("event and head_branch must be on every run or on none")
        if named and ("event" not in item or "head_branch" not in item):
            raise InputError("a classified run needs event and head_branch")
        if not isinstance(item["id"], str) or not item["id"].strip() or item["id"] in seen:
            raise InputError("run ids must be unique non-empty strings")
        seen.add(item["id"])
        conclusion = item["conclusion"]
        if conclusion is not None and (
                not isinstance(conclusion, str)
                or conclusion not in BAD | {"success", "neutral", "skipped"}):
            raise InputError("conclusion is not a known CI result")
        event = branch = pull = None
        if named:
            event, branch = item["event"], item["head_branch"]
            if not isinstance(event, str) or not event.strip():
                raise InputError("event must be a non-empty string")
            if not isinstance(branch, str) or not branch.strip():
                raise InputError("head_branch must be a non-empty string")
            pull = item.get("pull_number")
            if pull is not None and (event != "pull_request" or type(pull) is not int or pull < 1):
                raise InputError("pull_number must be a positive integer on pull_request")
        rows.append({
            "id": item["id"], "sha": _sha(item["sha"]),
            "at": _stamp(item["created_at"]), "conclusion": conclusion,
            "event": event, "branch": branch, "pull_number": pull,
        })
    return rows, bool(classified)


def _tests(items):
    if not isinstance(items, list) or len(items) > 10000:
        raise InputError("tests must be a list of at most 10000")
    rows = []
    for item in items:
        if not isinstance(item, dict) or set(item) != TEST_KEYS:
            raise InputError("each test must have name, sha, created_at, and conclusion")
        if not isinstance(item["name"], str) or not item["name"].strip():
            raise InputError("test name must be a non-empty string")
        if item["conclusion"] not in ("pass", "fail"):
            raise InputError("test conclusion must be pass or fail")
        rows.append({
            "name": item["name"], "sha": _sha(item["sha"]),
            "at": _stamp(item["created_at"]), "conclusion": item["conclusion"],
        })
    return rows


def _streak(rows):
    by_day = {}
    red = []
    for row in rows:
        if row["conclusion"] in BAD or row["conclusion"] is None:
            red.append(row["id"])
        bucket = by_day.setdefault(_day(row["at"]), [])
        bucket.append(row["conclusion"])
    health = {}
    for day, conclusions in by_day.items():
        bad = any(item in BAD or item is None for item in conclusions)
        healthy = (not bad) and any(item == "success" for item in conclusions)
        health[day] = healthy
    day = max(health)
    streak = 0
    while health.get(day) is True:
        streak += 1
        day -= timedelta(days=1)
    return streak, sorted(red)


def _flaky(rows):
    by_name = {}
    for row in rows:
        by_name.setdefault(row["name"], []).append(row)
    flaky, kept = [], []
    for name, events in by_name.items():
        events.sort(key=lambda item: item["at"])
        flips = []
        previous = None
        seen_fail = {}
        for event in events:
            if previous is not None and event["conclusion"] != previous:
                flips.append(event["at"])
            if event["conclusion"] == "fail":
                seen_fail[event["sha"]] = event["at"]
            elif event["sha"] in seen_fail and event["at"] > seen_fail[event["sha"]]:
                kept.append({"name": name, "sha": event["sha"]})
            previous = event["conclusion"]
        for start in flips:
            count = sum(1 for other in flips if timedelta(0) <= other - start <= timedelta(days=FLAKY_DAYS))
            if count >= 2:
                flaky.append(name)
                break
    return sorted(set(flaky)), sorted(kept, key=lambda item: (item["name"], item["sha"]))


def _is_gate(row):
    return row["event"] in GATE_EVENTS and row["branch"] == "main"


def _red_ids(rows):
    return [row["id"] for row in rows if row["conclusion"] in BAD or row["conclusion"] is None]


def assess(raw):
    document = _loads(raw)
    keys = set(document) if isinstance(document, dict) else set()
    if not isinstance(document, dict) or not {"schema_version", "zone", "runs"} <= keys <= {"schema_version", "zone", "runs", "tests"}:
        raise InputError("keys must be schema_version, zone, runs, and optional tests")
    if document["schema_version"] != "ci-window/v1":
        raise InputError("schema_version must be ci-window/v1")
    if document["zone"] != ZONE:
        raise InputError("zone must be Asia/Shanghai")
    rows, classified = _runs(document["runs"])
    if classified:
        gate = [row for row in rows if _is_gate(row)]
        candidates = [row for row in rows if row["event"] == "pull_request"]
        streak, _ = _streak(gate) if gate else (0, [])
        candidate_red = _red_ids(candidates)
        red = sorted(set(_red_ids(rows)))
        denominator = "split"
        business_pass_count = 0
        stage4_credit = 0
        unidentified = sum(1 for row in candidates if row["pull_number"] is None)
        seen_candidates = len({row["pull_number"] for row in candidates if row["pull_number"] is not None})
    else:
        streak, red = _streak(rows)
        candidate_red = []
        denominator = "unclassified"
        business_pass_count = "NOT_TESTED"
        stage4_credit = "NOT_TESTED"
        unidentified = "NOT_TESTED"
        seen_candidates = "NOT_TESTED"
    findings = ["runs_not_observed"]
    if streak < REQUIRED_DAYS:
        findings.append("window_short")
    if "tests" in document:
        flaky, kept = _flaky(_tests(document["tests"]))
        flaky_observed = "checked"
        if flaky:
            findings.append("flaky")
        if kept:
            findings.append("rerun_does_not_erase")
    else:
        flaky, kept, flaky_observed = [], [], "NOT_TESTED"
    report = {
        "schema_version": "ci-window-report/v1",
        "zone": ZONE,
        "denominator": denominator,
        "healthy_streak_days": streak,
        "window_met": False,
        "gate_window_met": "NOT_TESTED",
        "runs_observed": "NOT_TESTED",
        "red_run_ids": red,
        "candidate_red_run_ids": sorted(candidate_red),
        "candidates_seen": seen_candidates,
        "unidentified_candidate_runs": unidentified,
        "business_pass_count": business_pass_count,
        "stage4_credit": stage4_credit,
        "drill_observed": "NOT_TESTED",
        "flaky_tests": flaky,
        "flaky_observed": flaky_observed,
        "reruns_kept_red": kept,
        "findings": findings,
        "m2_granted": False,
        "stage_granted": False,
        "s2_judgment": "NOT_TESTED",
    }
    return (1 if findings else 0), report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log")
    args = parser.parse_args(argv)
    try:
        with Path(args.log).open("rb") as handle:
            raw = handle.read(MAX_BYTES + 1)
        code, report = assess(raw)
    except (InputError, OSError, UnicodeError) as error:
        report, code = {
            "schema_version": "ci-window-report/v1",
            "result": "INPUT_ERROR",
            "reason": str(error),
            "m2_granted": False,
            "stage_granted": False,
            "s2_judgment": "NOT_TESTED",
        }, 5
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
