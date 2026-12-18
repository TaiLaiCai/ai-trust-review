"""Read-only reconciliation of normalized stage receipts. No authorization decisions."""
import hashlib
import re

STAGES = ("authorization", "dispatch", "processed", "outcome")
ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
HEAD = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"[0-9a-f]{64}")


def matches(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def reconcile(task, head, receipts):
    """Check one attempt against caller-pinned identity, in delivery order."""
    if not matches(ID, task) or not matches(HEAD, head):
        raise ValueError("invalid expected identity")
    if type(receipts) is not list or len(receipts) > 1024:
        raise ValueError("expected up to 1024 receipts")
    seen = {}
    duplicates = []
    conflicts = []
    for index, row in enumerate(receipts):
        if type(row) is not dict or set(row) != {"task", "head", "stage", "sha256"}:
            raise ValueError(f"invalid fields at {index}")
        stage = row["stage"]
        digest = row["sha256"]
        if not (matches(ID, row["task"]) and matches(HEAD, row["head"])
                and type(stage) is str and stage in STAGES and matches(DIGEST, digest)):
            raise ValueError(f"invalid receipt at {index}")
        if (row["task"], row["head"]) != (task, head):
            conflicts.append((index, "identity"))
        elif stage in seen:
            if digest == seen[stage]:
                duplicates.append(index)
            else:
                conflicts.append((index, "digest"))
        elif digest in seen.values():
            conflicts.append((index, "reused_evidence"))
        elif stage != STAGES[len(seen)]:
            conflicts.append((index, "order"))
        else:
            seen[stage] = digest

    missing = [s for s in STAGES if s not in seen]
    state = "CONFLICT" if conflicts else "NOT_TESTED" if missing else "CONSISTENT"
    return dict(state=state, first=seen, duplicates=duplicates, conflicts=conflicts,
                missing=missing, independent_verification="NOT_TESTED")


if __name__ == "__main__":
    # Fixed synthetic demonstration, never read commands from receipts.
    import json
    rows = [dict(task="demo", head="a" * 40, stage=s,
                 sha256=hashlib.sha256(s.encode()).hexdigest()) for s in STAGES]
    for sample in (rows[:2], rows + [rows[1]], rows + [dict(rows[1], sha256="0"*64)]):
        print(json.dumps(reconcile("demo", "a"*40, sample)))
