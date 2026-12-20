"""Compare two bounded synthetic receipts. Never execute payloads or grant trust."""
from .check import DIGEST, HEAD, ID, matches

STATES = ("PASS", "FAIL", "NOT_TESTED")


def compare(task, before, after, suite, cases, baseline, candidate):
    """The caller pins the identities, manifest digest, and case set independently."""
    if not (matches(ID, task) and matches(HEAD, before) and matches(HEAD, after)
            and before != after and matches(DIGEST, suite)):
        raise ValueError("invalid comparison identity")
    if not (type(cases) is list and 1 <= len(cases) <= 1024
            and all(matches(ID, key) for key in cases) and len(set(cases)) == len(cases)):
        raise ValueError("expected unique case IDs")
    report = dict(state="NOT_TESTED", fixed=[], regressed=[], remaining=[],
                  missing=[], conflicts=[], independent_verification="NOT_TESTED")
    runs = []
    for label, row, head in (("baseline", baseline, before), ("candidate", candidate, after)):
        if row is None:
            runs.append({})
            continue
        if type(row) is not dict or set(row) != {"task", "head", "suite", "results"}:
            raise ValueError("invalid receipt fields")
        results = row["results"]
        if not (type(results) is dict and len(results) <= 1024
                and all(matches(ID, key) and type(value) is str and value in STATES
                        for key, value in results.items())):
            raise ValueError("invalid results")
        if (not matches(ID, row["task"]) or not matches(HEAD, row["head"])
                or not matches(DIGEST, row["suite"])):
            raise ValueError("invalid receipt identity")
        if (row["task"], row["head"], row["suite"]) != (task, head, suite):
            report["conflicts"].append((label, "identity"))
        if set(results).difference(cases):
            report["conflicts"].append((label, "unexpected_case"))
        runs.append(results)
    if report["conflicts"]:
        report["state"] = "CONFLICT"
        return report
    for key in cases:
        left, right = (run.get(key, "NOT_TESTED") for run in runs)
        if "NOT_TESTED" in (left, right):
            report["missing"].append(key)
        elif left != right:
            report["fixed" if right == "PASS" else "regressed"].append(key)
        elif right == "FAIL":
            report["remaining"].append(key)
    if report["regressed"]:
        report["state"] = "REGRESSION"
    elif not report["missing"]:
        report["state"] = "COMPARABLE"
    return report
