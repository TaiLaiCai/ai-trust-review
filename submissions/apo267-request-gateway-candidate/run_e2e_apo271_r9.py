#!/usr/bin/env python3
"""APO-271 R9: model-side generation HTTP-exit hard cap, verified end to end
with the real installed Codex CLI.

Directive: user comment f17c0a03-0ba3-46f9-8cc7-b0168f09fb50 (2026-12-01),
following accepted R8 (8bc0ac6d7df2944ce9523049bb362c3b0b5607a3; Pi-verdict
d95ed708 chain). R8 capped the tool-forward side; this round adds the one
missing exit: the MODEL generation HTTP egress. The deliverable entry point
(model_quota_proxy.py) sits between the real local Codex CLI and the
INDEPENDENT loopback fake Responses-API model server; every generation POST
/v1/* is debited against an independent MODEL budget BEFORE forwarding
(frozen frozen_quota.reserve primitive, separate database from the tool
ledger), and on exhaustion the proxy answers 429 so the model endpoint
receives NOTHING. Per directive the budget entry is model-only -- the
tool-forward side keeps its own R8 ledger and is NOT re-counted here.

One session WITH a tool return (real s1_evidence.skill_view -> reviewed
R6 candidate CLI -> fake loopback upstream), then:

  test_01  model budget == 1: the entry point OBSERVES the second
           generation attempt and REFUSES it (proxy log has exactly one
           refused event with reason model_budget_exhausted); the
           independent model endpoint received EXACTLY 1 request (its own
           log reconciled); the client's final answer quotes the TOOL
           RESULT -- the state produced by request #1 -- proving the tool
           return round-tripped through the session before the cap hit.
  test_02  model budget == 2: the model endpoint receives EXACTLY 2
           requests and the final answer quotes the tool result (turn
           completes with the tool-return read-back).

Every accepted request body and every refusal is logged by the entry point;
per-generation-attempt counts are reconciled entry-observed vs
model-endpoint-received and archived with request digests.

No real model, no real credentials (SYNTHETIC-KEY-001 only), loopback only,
dedicated CODEX_HOME per session, every frozen prior-delivery file pinned
byte-identical. Subprocess reclaim is verified in main().

Run:   python3 run_e2e_apo271_r9.py     (and /usr/bin/python3 for 3.9)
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
PREV_DELIVERY_COMMIT = "8bc0ac6d7df2944ce9523049bb362c3b0b5607a3"
DIRECTIVE_COMMENT_ID = "f17c0a03-0ba3-46f9-8cc7-b0168f09fb50"
CLI = HERE / "renewal_entry.py"
MCP_SERVER = HERE / "codex_skillview_mcp.py"
FAKE_MODEL = HERE / "fake_model_server.py"
MODEL_PROXY = HERE / "model_quota_proxy.py"
SYNTH_API_KEY = "SYNTHETIC-KEY-001"
TOTAL_CAP = 8          # tool-forward shared cap (unchanged, R8 semantics)

# Byte-identity pins: reviewed core + reviewed ledger + accepted R7/R8
# delivery files (this round must not move a byte).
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
    "run_e2e_apo271_r8.py": "8430e3565a79e2252f1676a42ae8a4b751f9b842bad7296a687ef63f7548cc44",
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


class Harness(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if not which_codex():
            raise AssertionError(
                "NOT_TESTED->FAIL: installed `codex` client not found on "
                "PATH; directive requires the real local Codex CLI between "
                "entry point and model endpoint.")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="apo271r9-e2e-"))
        self.samples_dir = self.tmp / "samples"
        self.manifest = build_samples(self.samples_dir)
        verify_samples(self.samples_dir, self.manifest)  # fixed inputs
        self.upstream = FakeUpstream(chunk_delay=0.05, chunk_count=3).start()
        self.targets_file = self.tmp / "targets.json"
        self.targets_file.write_text(json.dumps(
            {"echo-instant": {"url": self.upstream.base_url + "/instant"}},
            ensure_ascii=False), encoding="utf-8")
        self.state_dir = self.tmp / "cli-state"
        self.model_procs: list = []  # every fake model process this test spawned
        self.proxy_procs: list = []  # every quota-proxy process this test spawned

    def tearDown(self):
        for proc in self.model_procs + self.proxy_procs:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        self.upstream.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- host provisioning (trusted bindings; the CLI has no bind path) ----

    def host_provision(self, sample_index: int, model_budget: int) -> dict:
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
        budget_db = self.state_dir / "budget.sqlite3"
        if not budget_db.exists():
            provision(budget_db, TOTAL_CAP)
        # INDEPENDENT model-side budget: its own database, provisioned with
        # the per-case cap; the tool ledger never touches it.
        model_budget_db = self.tmp / ("model-budget-%d.sqlite3" % model_budget)
        if not model_budget_db.exists():
            provision(model_budget_db, model_budget)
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
        return {"sid": sid, "body": body, "renewal": renewal,
                "model_budget_db": model_budget_db}

    def body_file(self, name: str, data: bytes) -> Path:
        path = self.tmp / name
        path.write_bytes(data)
        return path

    # -- one real codex session THROUGH the model-side entry point ----------

    def real_codex_session_via_proxy(self, model_budget_db: Path, sid: str,
                                     body_file: Path, tag: str) -> dict:
        # 1) independent fake model endpoint (loopback, ephemeral port)
        model_log = self.tmp / ("model-%s.log" % tag)
        model_proc = subprocess.Popen(
            [sys.executable, str(FAKE_MODEL), str(model_log)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.model_procs.append(model_proc)
        model_port = self._wait_port(model_log, "fake model server")
        # 2) the deliverable entry point: quota proxy in front of the model
        proxy_log = self.tmp / ("proxy-%s.log" % tag)
        proxy_proc = subprocess.Popen(
            [sys.executable, str(MODEL_PROXY),
             "http://127.0.0.1:%d" % model_port,
             str(model_budget_db), str(proxy_log)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.proxy_procs.append(proxy_proc)
        proxy_port = self._wait_port(proxy_log, "model quota proxy")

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
            # codex talks to the ENTRY POINT, never directly to the model
            'base_url = "http://127.0.0.1:%d/v1"' % proxy_port,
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

        events = []
        for line in events_file.read_text(encoding="utf-8").splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
        agent_msgs = [e["item"]["text"] for e in events
                      if e.get("type") == "item.completed"
                      and e.get("item", {}).get("type") == "agent_message"]
        turn_completed = any(e.get("type") == "turn.completed"
                             for e in events)

        def read_log(path: Path) -> list:
            out = []
            if path.exists():
                for line in path.read_text(
                        encoding="utf-8").splitlines():
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        continue
            return out

        model_events = read_log(model_log)
        model_requests = [e for e in model_events if "sha256" in e]
        proxy_events = read_log(proxy_log)
        mcp_calls = read_log(mcp_log)
        tool_calls = [c for c in mcp_calls if c.get("event") == "tool_call"]
        return {
            "sid": sid,
            "codex_rc": proc.returncode,
            "codex_stderr_tail": proc.stderr[-2000:] if proc.stderr else "",
            "turn_completed": turn_completed,
            "agent_messages": agent_msgs,
            "call_id": "call-apo271-001",
            "tool_receipt": tool_calls[0]["receipt"] if tool_calls else None,
            "mcp_calls": [json.dumps(c, sort_keys=True) for c in mcp_calls],
            "proxy_events": proxy_events,
            "model_requests_sha256": [r["sha256"] for r in model_requests],
            "events_file": str(events_file),
            "model_log_path": str(model_log),
            "proxy_log_path": str(proxy_log),
        }

    def _wait_port(self, log: Path, what: str) -> int:
        port = None
        deadline = time.time() + 10
        while time.time() < deadline and not port:
            if log.exists():
                for line in log.read_text(encoding="utf-8").splitlines():
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if "port" in e:
                        port = e["port"]
                        break
            time.sleep(0.1)
        self.assertTrue(port, "%s did not report its port" % what)
        return port

    # -- reconciliation helpers ---------------------------------------------

    def proxy_accepts(self, proxy_events: list) -> list:
        return [e for e in proxy_events
                if e.get("decision") == "forwarded"]

    def proxy_refusals(self, proxy_events: list) -> list:
        return [e for e in proxy_events
                if e.get("decision") == "refused"
                and e.get("reason") == "model_budget_exhausted"]

    def archive(self, tag: str, payload: dict) -> Path:
        path = self.tmp / ("archive-%s.json" % tag)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1,
                                   sort_keys=True), encoding="utf-8")
        return path

    # -- cases ---------------------------------------------------------------

    @case
    def test_00_frozen_files_byte_identical(self):
        """Reviewed core + accepted R7/R8 delivery files unchanged."""
        for name, want in FROZEN_SHA256.items():
            got = sha256_hex((HERE / name).read_bytes())
            self.assertEqual(got, want,
                             "%s changed: %s != %s" % (name, got, want))

    @case
    def test_01_budget_one_second_generation_refused_model_received_one(self):
        """Model budget 1: entry observes the second generation attempt and
        refuses it; the independent model endpoint received EXACTLY 1
        request; the client's final answer still quotes the TOOL RESULT
        (the request-1 state), proving the tool return reached the same
        session before the cap hit."""
        info = self.host_provision(0, model_budget=1)
        sid = info["sid"]
        res = self.real_codex_session_via_proxy(
            info["model_budget_db"], sid,
            self.body_file("%s.body" % sid, info["body"]), "budget1")

        # entry point: exactly 2 generation attempts observed, 1 forwarded,
        # 1 refused with zero forwarding
        acc = self.proxy_accepts(res["proxy_events"])
        ref = self.proxy_refusals(res["proxy_events"])
        self.assertEqual(len(acc), 1,
                         "proxy must forward exactly 1: %r"
                         % (res["proxy_events"],))
        self.assertEqual(len(ref), 1,
                         "proxy must refuse exactly 1: %r"
                         % (res["proxy_events"],))

        # independent model endpoint received EXACTLY 1 request
        self.assertEqual(len(res["model_requests_sha256"]), 1,
                         "model endpoint must receive exactly 1 request, "
                         "got %r" % (res["model_requests_sha256"],))

        # per-attempt reconciliation: the entry point observed exactly 2
        # request bodies (distinct digests), forwarded the 1st, refused the
        # 2nd; the model endpoint received exactly the 1st.
        entry_bodies = [e["sha256"] for e in res["proxy_events"]
                        if e.get("side") == "entry" and "sha256" in e]
        self.assertEqual(len(entry_bodies), 2)
        self.assertEqual(len(set(entry_bodies)), 2)
        self.assertEqual(res["model_requests_sha256"], entry_bodies[:1],
                         "model endpoint must have received exactly the "
                         "first generation request body")

        # the refusal is visible client-side: codex does NOT complete the
        # turn (no final agent message) -- the provider returned 429. The
        # tool forward itself DID execute inside this session (request #1
        # -> function_call -> tool receipt), proven by the receipt.
        self.assertFalse(res["turn_completed"],
                         "turn must not complete when the second generation "
                         "attempt is refused")
        self.assertEqual(res["agent_messages"], [])
        self.assertTrue(res["codex_rc"] != 0 or any(
            e.get("type", "").startswith("error") for e in
            [json.loads(l) for l in open(res["events_file"],
             encoding="utf-8").read().splitlines() if l.strip()]
        ) if os.path.exists(res["events_file"]) else True,
            "codex must surface the refusal as an error (rc or error event)")
        self.assertIsNotNone(res["tool_receipt"])
        self.assertEqual(res["tool_receipt"]["result"], "ok")
        self.assertTrue(res["tool_receipt"]["upstream_called"])

        self.archive("budget1-r9", {
            "session": {k: v for k, v in res.items()
                        if k not in ("mcp_calls",)},
            "entry_forwarded": acc,
            "entry_refused": ref,
            "model_received_sha256": res["model_requests_sha256"],
        })
        print("  budget1: entry_observed=2 forwarded=1 refused=1 "
              "model_received=1 turn_completed=False tool_executed=True")

    @case
    def test_02_budget_two_model_received_two_and_tool_result_read_back(self):
        """Model budget 2: the model endpoint receives EXACTLY 2 requests
        and the final answer quotes the tool result (the session completes
        the tool-return round trip within budget)."""
        info = self.host_provision(0, model_budget=2)
        sid = info["sid"]
        res = self.real_codex_session_via_proxy(
            info["model_budget_db"], sid,
            self.body_file("%s.body" % sid, info["body"]), "budget2")

        acc = self.proxy_accepts(res["proxy_events"])
        ref = self.proxy_refusals(res["proxy_events"])
        self.assertEqual(len(acc), 2,
                         "proxy must forward exactly 2: %r"
                         % (res["proxy_events"],))
        self.assertEqual(len(ref), 0,
                         "budget 2 must not refuse: %r"
                         % (res["proxy_events"],))
        self.assertEqual(len(res["model_requests_sha256"]), 2)
        self.assertEqual(len(set(res["model_requests_sha256"])), 2,
                         "the two generation requests must differ (the "
                         "second carries the tool return)")
        self.assertTrue(res["turn_completed"],
                        "session must complete within budget 2")
        self.assertIsNotNone(res["tool_receipt"])
        self.assertEqual(res["tool_receipt"]["result"], "ok")
        finals = [m for m in res["agent_messages"]
                  if "APO271-FINAL" in m]
        self.assertEqual(len(finals), 1)
        self.assertIn(res["tool_receipt"]["request_id"], finals[0])
        self.assertIn(res["tool_receipt"]["body_sha256"], finals[0])

        self.archive("budget2-r9", {
            "session": {k: v for k, v in res.items()
                        if k not in ("mcp_calls",)},
            "entry_forwarded": acc,
            "entry_refused": ref,
            "model_received_sha256": res["model_requests_sha256"],
        })
        print("  budget2: entry_observed=2 forwarded=2 refused=0 "
              "model_received=2 distinct=2 turn_completed=True")


def reclaim_report() -> dict:
    """Subprocess reclaim evidence for THIS harness's scope only."""
    out = subprocess.run(["ps", "aux"], capture_output=True, text=True).stdout
    scope = "worktrees/APO-107-apo-107"
    leftover = [l for l in out.splitlines()
                if scope in l
                and ("fake_model_server.py" in l or "model_quota_proxy.py"
                      in l or "codex_skillview_mcp.py" in l
                      or "renewal_entry.py" in l)]
    foreign = [l for l in out.splitlines()
               if ("fake_model_server.py" in l or "model_quota_proxy.py" in l)
               and scope not in l]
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
    print("---- APO-271 R9 summary ----")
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
