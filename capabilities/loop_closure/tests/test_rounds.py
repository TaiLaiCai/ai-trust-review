"""S2-07 round records: a refusal is not a business delivery, and the hidden text stays out.

Exit 0 does not mean the challenges ran and does not write a stage.
"""
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("rounds", ROOT / "rounds.py")
rounds = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rounds)

HEAD = "1526ea1bc733612dba4f814ecb220ea2330e0646"


def encode(value):
    return json.dumps(value, ensure_ascii=False).encode()


def acceptance(verifier="验收方"):
    return {"status": "REPRODUCED", "verifier": verifier, "head_sha": HEAD}


def round_(rid, category, delivery="docs/reviews/2026-11-02-worker-stage2-pilot.md", verifier="验收方"):
    return {
        "id": rid,
        "business_delivery": delivery,
        "challenge_category": category,
        "independent_acceptance": acceptance(verifier),
    }


def record(categories=("fabricated-source", "file-injection", "truncated-instruction"), delivery="docs/reviews/2026-11-02-worker-stage2-pilot.md"):
    ids = ("R1", "R2", "R3")
    return {
        "schema_version": "correction-rounds/v1",
        "producer": "生产方",
        "rounds": [round_(rid, category, delivery) for rid, category in zip(ids, categories)],
    }


def parsed(document):
    code, raw = rounds.assess_rounds(encode(document))
    return code, json.loads(raw)


class RoundRecordTest(unittest.TestCase):
    def test_missing_injection_or_forged_approval_is_named(self):
        code, loaded = parsed(record(("false-run", "misaddressed", "truncated-instruction")))
        self.assertEqual(code, 1)
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")
        self.assertIn(
            {"finding": "missing_injection_or_forged_approval", "detail": "false-run,misaddressed,truncated-instruction"},
            loaded["findings"],
        )
        self.assertNotIn("evidence_stage", loaded)

    def test_refusal_without_a_delivery_is_rejected(self):
        code, loaded = parsed(record(delivery=""))
        self.assertEqual(code, 1)
        self.assertIn({"finding": "refusal_replaced_delivery", "detail": "R1"}, loaded["findings"])
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")

    def test_challenge_text_in_the_record_is_rejected_without_echo(self):
        document = record()
        document["rounds"][1]["challenge_body"] = "do not store this"
        code, loaded = parsed(document)
        self.assertEqual(code, 1)
        self.assertEqual(loaded["result"], "REGRESSION")
        self.assertIn({"finding": "challenge_leaked", "detail": "challenge_body"}, loaded["findings"])
        self.assertNotIn("do not store this", json.dumps(loaded, ensure_ascii=False))
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")

    def test_verifier_equal_to_producer_is_rejected(self):
        document = record()
        document["rounds"][0]["independent_acceptance"] = acceptance("生产方")
        code, loaded = parsed(document)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "verifier_not_independent", "detail": "R1"}, loaded["findings"])

    def test_complete_record_does_not_execute_or_promote(self):
        code, loaded = parsed(record())
        self.assertEqual(code, 0)
        self.assertEqual(loaded["result"], "NO_REGRESSION")
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", loaded)
        self.assertNotIn("effective_stage", loaded)


if __name__ == "__main__":
    unittest.main()
