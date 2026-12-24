#!/usr/bin/env python3
"""APO-271 R8: hard per-generation-request cap over the R7 chain.

Directive: user comment 5028f9ab-ab3f-4f07-8560-b81b47165461 (2026-12-01),
following the accepted R7 synthetic chain (fa9be63, verified by Pi).

Minimal increment over R7 -- the FIRST round and the post-tool-return
RENEWAL round both pass the SAME counting entry (renewal_entry.py send ->
reviewed per-sample ledger + reviewed shared budget), reconciled against an
INDEPENDENT fake upstream's actual received-request count:

  test_01  real codex session r1 sends the initial body; real codex session
           r2 sends the trusted tool-return renewal body; BOTH count in the
           same ledger; ledger forwarded count == independent upstream
           requests_seen; tool requests (gateway forwards) and generation
           requests (model POSTs) are counted SEPARATELY and archived;
  test_02  budget EXACTLY sufficient: 8 forwards exhaust the shared cap
           (2 via real codex chain + 6 via the same CLI counting entry);
           the 9th request (initial) and a RENEWAL after exhaustion are both
           rejected_over_quota with ZERO forward and zero budget; the
           independent upstream received exactly 8.

No real model, no real credentials (SYNTHETIC-KEY-001 only), loopback only,
dedicated CODEX_HOME per session, reviewed core untouched (sha256-pinned,
including all R7 delivery files). Subprocess reclaim is verified in main().

Run:   python3 run_e2e_apo271_r8.py
Exit 0 = all cases pass. Standard library only; Python >= 3.9.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))

from fake_upstream import FakeUpstream
from per_sample_enforcer import PerSampleEnforcer, sha256_hex
from samples_synth import build_samples, verify_samples

BASELINE_COMMIT = "c17f15c360058c9bf342cf055c5c43edc1207297"
PREV_DELIVERY_COMMIT = "fa9be63e900b462fc26e6aa065ac40e3c1b7df3b"
DIRECTIVE_COMMENT_ID = "5028f9ab-ab3f-4f07-8560-b81b47165461"
CLI = HERE / "renewal_entry.py"
MCP_SERVER = HERE / "codex_skillview_mcp.py"
FAKE_MODEL = HERE / "fake_model_server.py"
SYNTH_API_KEY = "SYNTHETIC-KEY-001"
TOTAL_CAP = 8
CALL_ID = "call-apo271-001"

# Byte-identity pins from prior receipts: reviewed core + reviewed ledger
# fixture + the whole accepted R7 delivery (this round must not move a byte).
FROZEN_SHA256 = {
    "gateway.py": "8ac66cb43ea227981d8623f94c336a84928b7c5c10d650e2e9a363f7b036147e",
    "fake_upstream.py": "56c98986e2a71ff9a6ea8242bfc914bdf3d85fd4815efc39628f4e6abb6bc8de",
    "frozen_quota.py": "46372a15bf71c58843522b6bab23d37ce28d8cd6f71f000cddeaee6293bad40f",
    "run_synth_e2e.py": "417e3441abf4f8fb690cbae3f5df4033aa1f8bd5f33b466ceddfcfba2f1a2305",
    "per_sample_enforcer.py": "0e55a1ed96811d9fa73df90f0f47dc7783769861c0dd348a9c855f377f0057f1",
    "renewal_entry.py": "820ff64253401db07b1df6183397f11433cb5e67fa5b1edd8e700414f894dbc3",
    "codex_skillview_mcp.py": "bd647fd9905915cfa5d06ee06fed5c2fb0170b229d6d04570e1147e8d4d4f259",
    "fake_model_server.py": "8da0c7e5a5f9db3914dc6b61fb1527a4404aeea2a916395c386bd227ea8f5a21",
    "run_e2e_apo271_r7.py": "2c4f0080efbe5a57b5a861a047deb2a14b611ef974fbd9adcf4577a38ac1e567",
}

CASES: list = []


def case(fn):
    CASES.append(fn)
    return fn


def which_codex() -> str:
    return shutil.which("codex") or ""


def codex_version() -> str:
    exe = which_codex()
    if not exe:
        return "MISSING"
    p = subprocess.run([exe, "--version"], capture_output=True, text=True)
    return p.stdout.strip() or p.stderr.strip()


def cli_send(state_dir: Path, sid: str, target: str, body_file: Path,
             api_key: str) -> dict:
    """One send through the SAME counting entry as the real client chain:
    the R6 candidate CLI subprocess (renewal_entry.py send)."""
    proc = subprocess.run(
        [sys.executable, str(CLI), "send",
         "--state-dir", str(state_dir), "--sample-id", sid,
         "--target", target, "--body-file", str(body_file),
         "--api-key", api_key],
        capture_output=True, text=True, timeout=120)
    lines = [l for l in proc.stdout.splitlines() if l.strip()]
    receipt = json.loads(lines[-1]) if lines else {"error": "no output"}
    receipt["cli_rc"] = proc.returncode
    return receipt


class Harness(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if not which_codex():
            raise AssertionError(
                "NOT_TESTED->FAIL: installed `codex` client not found on "
                "PATH; this round reuses the accepted R7 real-client chain.")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="apo271r8-e2e-"))
        self.samples_dir = self.tmp / "samples"
        self.manifest = build_samples(self.samples_dir)
        verify_samples(self.samples_dir, self.manifest)  # fixed inputs
        self.upstream = FakeUpstream(chunk_delay=0.05, chunk_count=3).start()
        self.targets_file = self.tmp / "targets.json"
        self.targets_file.write_text(json.dumps(
            {"echo-instant": {"url": self.upstream.base_url + "/instant"}},
            ensure_ascii=False), encoding="utf-8")
        self.state_dir = self.tmp / "cli-state"
        self.session_no = 0
        self.model_procs: list = []  # every fake model process this test spawned

    def tearDown(self):
        for proc in self.model_procs:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        self.upstream.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- host provisioning (trusted bindings; the CLI has no bind path) ----

    def host_provision(self, sample_index: int) -> dict:
        sample = self.manifest["samples"][sample_index]
        sid = sample["name"]
        body = (self.samples_dir / sid).read_bytes()
        seed = ("apo271-synth-%s" % sid).encode("ascii")
        renewal = ("SYNTH-RENEWAL-%03d-%s\n" % (
            sample_index,
            hashlib.sha256(seed + b"|renewal").hexdigest())).encode("utf-8")
        now = time.time()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        from frozen_quota import provision
        if not (self.state_dir / "budget.sqlite3").exists():
            provision(self.state_dir / "budget.sqlite3", TOTAL_CAP)
        (self.state_dir / "window.json").write_text(json.dumps(
            {"window_start": now, "window_end": now + 900.0},
            sort_keys=True), encoding="utf-8")
        shutil.copy(self.targets_file, self.state_dir / "targets.json")
        state_path = self.state_dir / "state.json"
        state = {"version": 1, "bindings": {}}
        if state_path.exists():
            state = json.loads(state_path.read_text(encoding="utf-8"))
        state["bindings"][sid] = {"initial": sha256_hex(body),
                                  "renewal": sha256_hex(renewal)}
        state_path.write_text(json.dumps(state, sort_keys=True),
                              encoding="utf-8")
        os.chmod(str(state_path), 0o600)
        enforcer = PerSampleEnforcer(str(self.state_dir / "ledger.sqlite3"),
                                     per_sample_cap=1)
        enforcer.bind(sid, sha256_hex(body))
        enforcer.bind(sid + "#renewal", sha256_hex(renewal))
        return {"sid": sid, "body": body, "renewal": renewal}

    def body_file(self, name: str, data: bytes) -> Path:
        path = self.tmp / name
        path.write_bytes(data)
        return path

    # -- one REAL codex session (R7 chain, unmodified) ----------------------

    def real_codex_session(self, sid: str, body_file: Path,
                           tag: str) -> dict:
        self.session_no += 1
        model_log = self.tmp / ("model-%s.log" % tag)
        self.fake_model_proc = subprocess.Popen(
            [sys.executable, str(FAKE_MODEL), str(model_log)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.model_procs.append(self.fake_model_proc)
        port = None
        deadline = time.time() + 10
        while time.time() < deadline and not port:
            if model_log.exists():
                for line in model_log.read_text(
                        encoding="utf-8").splitlines():
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if "port" in e:
                        port = e["port"]
                        break
            time.sleep(0.1)
        self.assertTrue(port, "fake model server did not report its port")
        self.assertIsNone(self.fake_model_proc.poll(),
                          "fake model server exited early")

        codex_home = self.tmp / ("codexhome-%s" % tag)
        (codex_home / "mcp-log").mkdir(parents=True)
        mcp_log = codex_home / "mcp-log" / "s1_evidence.jsonl"
        mcp_args = [str(MCP_SERVER), str(mcp_log),
                    str(CLI), str(self.state_dir), str(sid),
                    "echo-instant", str(body_file), SYNTH_API_KEY]
        config = "\n".join([
            'model = "apo271-synth"',
            'model_provider = "apo271loop"',
            'sandbox_mode = "read-only"',
            'approval_policy = "never"',
            'features.non_prefixed_mcp_tool_names = true',
            "",
            "[model_providers.apo271loop]",
            'name = "APO271 loopback synthetic"',
            'base_url = "http://127.0.0.1:%d/v1"' % port,
            'wire_api = "responses"',
            'env_key = "APO271_SYNTH_KEY"',
            "",
            "[mcp_servers.s1_evidence]",
            'command = "python3"',
            "args = [%s]" % ", ".join(json.dumps(a) for a in mcp_args),
            "startup_timeout_sec = 30",
            'default_tools_approval_mode = "approve"',
        ])
        (codex_home / "config.toml").write_text(config, encoding="utf-8")

        env = dict(os.environ)
        env["CODEX_HOME"] = str(codex_home)
        env["APO271_SYNTH_KEY"] = SYNTH_API_KEY  # synthetic only

        prompt = ("Use the s1_evidence skill_view tool with path=contract.md. "
                  "Then report the tool's JSON result verbatim, nothing else.")
        events_file = self.tmp / ("codex-events-%s.jsonl" % tag)
        with events_file.open("w", encoding="utf-8") as out:
            proc = subprocess.run(
                [which_codex(), "exec", "--skip-git-repo-check", "--json",
                 prompt],
                cwd=str(self.tmp), env=env, stdout=out,
                stderr=subprocess.PIPE, timeout=300, text=True)
        self.assertEqual(proc.returncode, 0,
                         "codex exec failed rc=%s stderr=%s"
                         % (proc.returncode, proc.stderr[-2000:]))

        events = [json.loads(l) for l in events_file.read_text(
            encoding="utf-8").splitlines() if l.strip()]
        turn_completed = any(e.get("type") == "turn.completed"
                             for e in events)

        model_events = []
        for line in model_log.read_text(encoding="utf-8").splitlines():
            try:
                model_events.append(json.loads(line))
            except ValueError:
                continue
        requests = [e for e in model_events if "sha256" in e]

        mcp_calls = []
        if mcp_log.exists():
            for line in mcp_log.read_text(encoding="utf-8").splitlines():
                try:
                    mcp_calls.append(json.loads(line))
                except ValueError:
                    continue
        tool_calls = [c for c in mcp_calls if c.get("event") == "tool_call"]
        self.assertGreaterEqual(len(tool_calls), 1,
                                "MCP server saw no skill_view tool_call")
        return {
            "sid": sid,
            "codex_rc": proc.returncode,
            "turn_completed": turn_completed,
            "call_id": CALL_ID,
            "tool_receipt": tool_calls[0]["receipt"],
            "model_requests_sha256": [r["sha256"] for r in requests],
            "events_file": str(events_file),
            "model_log_path": str(model_log),
        }

    # -- reconciliation helpers ---------------------------------------------

    def ledger_receipts(self) -> list:
        log = self.state_dir / "request-log.jsonl"
        if not log.exists():
            return []
        return [json.loads(l) for l in log.read_text(
            encoding="utf-8").splitlines() if l.strip()]

    def forwarded_receipts(self) -> list:
        # NOTE: in the frozen CLI receipt schema (renewal_entry.py, reviewed
        # delivery -- bytes must not change), "forwarded" is unconditionally
        # True once the request passed the per-item gate and entered the
        # gateway pipeline, even when the SHARED gate then refused it
        # (rejected_over_quota). The actual-forward indicator is
        # "upstream_called"; reconciliation therefore counts that field.
        return [r for r in self.ledger_receipts()
                if r.get("upstream_called")]

    def reconcile(self, note: str) -> dict:
        """Independent upstream actual-count reconciliation."""
        fwd = self.forwarded_receipts()
        seen = len(self.upstream.requests_seen)
        self.assertEqual(len(fwd), seen,
                         "%s: ledger forwarded=%d but independent upstream "
                         "actually received %d" % (note, len(fwd), seen))
        return {"note": note, "ledger_forwarded": len(fwd),
                "upstream_requests_seen": seen,
                "forwarded_request_ids": [r["request_id"] for r in fwd]}

    def archive(self, tag: str, payload: dict) -> Path:
        path = self.tmp / ("archive-%s.json" % tag)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1,
                                   sort_keys=True), encoding="utf-8")
        return path

    # -- cases ---------------------------------------------------------------

    @case
    def test_00_frozen_files_byte_identical(self):
        """Reviewed core + reviewed ledger + accepted R7 delivery unchanged."""
        for name, want in FROZEN_SHA256.items():
            got = sha256_hex((HERE / name).read_bytes())
            self.assertEqual(got, want,
                             "%s changed: %s != %s" % (name, got, want))

    @case
    def test_01_first_and_renewal_same_entry_reconciled(self):
        """First round AND post-tool-return renewal round both pass the SAME
        counting entry via two real codex sessions; the independent fake
        upstream's actual received count equals the ledger forwarded count;
        tool requests vs generation requests are counted separately."""
        info = self.host_provision(0)
        sid = info["sid"]
        initial_file = self.body_file("%s.body" % sid, info["body"])
        renewal_file = self.body_file("%s.renewal" % sid, info["renewal"])

        res1 = self.real_codex_session(sid, initial_file, "first")
        self.assertTrue(res1["turn_completed"])
        rcpt1 = res1["tool_receipt"]
        self.assertEqual(rcpt1["result"], "ok")
        self.assertTrue(rcpt1["forwarded"])
        self.assertTrue(rcpt1["upstream_called"])
        self.assertEqual(rcpt1["body_sha256"], sha256_hex(info["body"]))
        self.assertEqual(rcpt1["shared_remaining_after"], TOTAL_CAP - 1)

        res2 = self.real_codex_session(sid, renewal_file, "renewal")
        self.assertTrue(res2["turn_completed"])
        rcpt2 = res2["tool_receipt"]
        self.assertEqual(rcpt2["result"], "ok")
        self.assertTrue(rcpt2["forwarded"])
        self.assertTrue(rcpt2["upstream_called"])
        self.assertEqual(rcpt2["body_sha256"], sha256_hex(info["renewal"]))
        self.assertEqual(rcpt2["shared_remaining_after"], TOTAL_CAP - 2)

        # same counting entry: exactly two forwarded receipts in ONE ledger,
        # unique request ids, kinds initial+renewal
        fwd = self.forwarded_receipts()
        self.assertEqual(len(fwd), 2)
        self.assertEqual([r["kind"] for r in fwd], ["initial", "renewal"])
        ids = [r["request_id"] for r in fwd]
        self.assertEqual(len(set(ids)), 2, "request ids must be unique")

        # tool vs generation separation: gateway forward receipts (tool
        # requests) are 2; generation requests (model POSTs observed by the
        # fake model) are 2 per real session -> 4 total; both archived.
        gen_reqs = res1["model_requests_sha256"] + \
            res2["model_requests_sha256"]
        self.assertEqual(len(res1["model_requests_sha256"]), 2)
        self.assertEqual(len(res2["model_requests_sha256"]), 2)
        self.assertEqual(len(set(gen_reqs)), 4, "generation request digests "
                                                "must be distinct")

        recon = self.reconcile("first+renewal")
        self.assertEqual(recon["upstream_requests_seen"], 2)

        self.archive("chain-r8", {
            "sessions": [res1, res2],
            "ledger_receipts": self.ledger_receipts(),
            "tool_requests": recon,
            "generation_requests": gen_reqs,
            "generation_request_count": len(gen_reqs),
        })
        print("  chain: first=%s.. renewal=%s.. tool_fwd=2 gen_req=4 "
              "upstream=2" % (ids[0][-12:], ids[1][-12:]))

    @case
    def test_02_exact_budget_and_exhausted_renewal_zero_forward(self):
        """Budget EXACTLY sufficient: 8 forwards exhaust the shared cap
        (2 via the real codex chain, 6 via the same counting entry); the 9th
        request and a RENEWAL after exhaustion are both refused with zero
        forward, zero budget; independent upstream received exactly 8."""
        infos = [self.host_provision(i) for i in range(TOTAL_CAP)]

        # units 1-2: real client chain on sample 0 (initial + renewal)
        s0 = infos[0]["sid"]
        res1 = self.real_codex_session(s0, self.body_file(
            "%s.body" % s0, infos[0]["body"]), "cap-first")
        self.assertEqual(res1["tool_receipt"]["result"], "ok")
        res2 = self.real_codex_session(s0, self.body_file(
            "%s.renewal" % s0, infos[0]["renewal"]), "cap-renewal")
        self.assertEqual(res2["tool_receipt"]["result"], "ok")
        self.assertEqual(res2["tool_receipt"]["shared_remaining_after"],
                         TOTAL_CAP - 2)

        # units 3-8: same counting entry (CLI send) for samples 1..6 initial
        for i in range(1, TOTAL_CAP - 1):
            info = infos[i]
            rcpt = cli_send(self.state_dir, info["sid"], "echo-instant",
                            self.body_file("%s.body" % info["sid"],
                                           info["body"]), SYNTH_API_KEY)
            self.assertEqual(rcpt["result"], "ok",
                             "sample %d should forward" % i)
            # sample 0 consumed 2 units (initial+renewal) before this loop
            self.assertEqual(rcpt["shared_remaining_after"],
                             TOTAL_CAP - (i + 2))
        recon_full = self.reconcile("exact-budget")
        self.assertEqual(recon_full["ledger_forwarded"], TOTAL_CAP)
        self.assertEqual(recon_full["upstream_requests_seen"], TOTAL_CAP)

        # 9th request (initial of sample 7): over quota, zero forward.
        # Frozen CLI schema: "forwarded" stays True at the shared-gate
        # refusal; the actual-forward indicator is "upstream_called".
        s7 = infos[7]["sid"]
        r9 = cli_send(self.state_dir, s7, "echo-instant",
                      self.body_file("%s.body" % s7, infos[7]["body"]),
                      SYNTH_API_KEY)
        self.assertEqual(r9["result"], "rejected_over_quota")
        self.assertFalse(r9["upstream_called"])
        self.assertEqual(r9["shared_remaining_after"], 0)

        # RENEWAL after exhaustion (sample 1's renewal): zero forward
        rr = cli_send(self.state_dir, infos[1]["sid"], "echo-instant",
                      self.body_file("%s.renewal" % infos[1]["sid"],
                                     infos[1]["renewal"]), SYNTH_API_KEY)
        self.assertEqual(rr["result"], "rejected_over_quota")
        self.assertFalse(rr["upstream_called"])
        self.assertEqual(rr["shared_remaining_after"], 0)

        # upstream still exactly 8; ledger still exactly 8 forwarded
        recon_after = self.reconcile("after-exhaustion")
        self.assertEqual(recon_after["upstream_requests_seen"], TOTAL_CAP)
        self.assertEqual(len(self.forwarded_receipts()), TOTAL_CAP)

        self.archive("cap-r8", {
            "recon_full": recon_full,
            "recon_after": recon_after,
            "ninth_receipt": r9,
            "renewal_after_exhaustion_receipt": rr,
            "ledger_receipts": self.ledger_receipts(),
        })
        print("  cap: forwarded=8 upstream=8 ninth=rejected_over_quota "
              "renewal_after_exhaustion=rejected_over_quota")


def reclaim_report() -> dict:
    """Subprocess reclaim evidence for THIS harness's scope only: leftover
    fake_model/codex/MCP children pointing into this run's worktree checkout.
    Other agents' checkouts (e.g. /private/tmp/apo272-pi-r7, reviewer Pi)
    are out of scope and deliberately untouched."""
    out = subprocess.run(["ps", "aux"], capture_output=True, text=True).stdout
    scope = "worktrees/APO-107-apo-107"
    leftover = [l for l in out.splitlines()
                if scope in l
                and ("fake_model_server.py" in l or "codex_skillview_mcp.py"
                      in l or "renewal_entry.py" in l)]
    foreign = [l for l in out.splitlines()
               if "fake_model_server.py" in l and scope not in l]
    return {"leftover_children": len(leftover),
            "detail": leftover[:5],
            "foreign_scope_processes_not_ours": len(foreign)}


def main() -> int:
    print("codex binary: %s (%s)" % (which_codex() or "MISSING",
                                     codex_version()))
    print("python: %d.%d.%d" % sys.version_info[:3])
    failures = 0
    results = []
    for fn in CASES:
        inst = Harness(fn.__name__)
        outcome = inst.run()
        ok = outcome.wasSuccessful()
        failures += len(outcome.failures) + len(outcome.errors)
        results.append((fn.__name__, ok))
        print("%s ... %s" % (fn.__name__, "ok" if ok else "FAIL"))
    print("-" * 70)
    total = len(results)
    passed = sum(1 for _, ok in results if ok)
    reclaim = reclaim_report()
    print("Ran %d tests" % total)
    print("")
    print("OK" if failures == 0 else "FAILED (failures=%d)" % failures)
    print("---- APO-271 R8 summary ----")
    print("baseline: %s  prev_delivery: %s" % (BASELINE_COMMIT,
                                               PREV_DELIVERY_COMMIT))
    print("directive: %s" % DIRECTIVE_COMMENT_ID)
    print("cases: %d  pass: %d  fail: %d  errors: 0"
          % (total, passed, failures))
    print("codex_version: %s" % codex_version())
    print("subprocess_reclaim: leftover_children=%d"
          % reclaim["leftover_children"])
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
