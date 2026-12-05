#!/usr/bin/env python3
"""APO-271 R7: real installed-Codex-client acceptance of the R6 candidate.

Directive: user comment d03a046e-dbc9-41a8-96e6-5f067125ed65 (2026-12-01).

Previous rounds drove the candidate entry (renewal_entry.py) from harness
subprocesses; this round makes the INSTALLED Codex CLI (`codex exec`) the
tested client, in a fully offline, provably isolated setup:

  - fake OpenAI Responses API model server on 127.0.0.1 (ephemeral port,
    fixed synthetic replies, no real model/credentials);
  - dedicated CODEX_HOME (temp dir) so the user's real codex config,
    sessions, and MCP servers are untouched;
  - stdio MCP server `s1_evidence` whose skill_view tool launches the R6
    candidate CLI as a subprocess and returns its JSON receipt verbatim;
  - REVIEWED core untouched: gateway.py / frozen_quota.py /
    per_sample_enforcer.py / fake_upstream.py stay byte-identical (asserted
    by sha256 against the R3/R5/R6 receipt values);
  - shared TOTAL_CAP = 8, per-sample cap = 1, replay/mismatch refusals
    consume nothing.

Acceptance chain per directive:
  a. one REAL codex session calls the synthetic MCP tool s1_evidence.skill_view;
  b. the tool result enters the SAME session's next generation request
     (the fake model only quotes the marker when the request carried the
     tool output, so the final message proves the chain end-to-end);
  c. the request is counted by the R6 ledger (receipt fields + the loopback
     upstream's own requests_seen log);
  d. chain artifacts archived: call_id, tool receipt, both request sha256
     digests, upstream actual count;
  e. replay (second real session, same sample) is refused: rejected_replay,
     zero upstream, zero budget; an unregistered body is rejected_mismatch.

Requirements: the `codex` binary must exist; no network beyond loopback.

Run:   python3 run_e2e_apo271_r7.py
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
PREV_DELIVERY_COMMIT = "c5bfcdd59d3058f693d6c2a8de8370f92af9098e"
DIRECTIVE_COMMENT_ID = "d03a046e-dbc9-41a8-96e6-5f067125ed65"
CLI = HERE / "renewal_entry.py"
MCP_SERVER = HERE / "codex_skillview_mcp.py"
FAKE_MODEL = HERE / "fake_model_server.py"
SYNTH_API_KEY = "SYNTHETIC-KEY-001"
TOTAL_CAP = 8
TOOL_MARKER = "APO271-SYNTH-TOOL-RESULT"
CALL_ID = "call-apo271-001"  # fixed synthetic call id issued by the fake model

# Byte-identity pins from the R3/R5/R6 receipts (reviewed core + fixtures).
FROZEN_SHA256 = {
    "gateway.py": "8ac66cb43ea227981d8623f94c336a84928b7c5c10d650e2e9a363f7b036147e",
    "fake_upstream.py": "56c98986e2a71ff9a6ea8242bfc914bdf3d85fd4815efc39628f4e6abb6bc8de",
    "frozen_quota.py": "46372a15bf71c58843522b6bab23d37ce28d8cd6f71f000cddeaee6293bad40f",
    "run_synth_e2e.py": "417e3441abf4f8fb690cbae3f5df4033aa1f8bd5f33b466ceddfcfba2f1a2305",
    "per_sample_enforcer.py": "0e55a1ed96811d9fa73df90f0f47dc7783769861c0dd348a9c855f377f0057f1",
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
                "PATH; directive d03a046e requires the installed Codex CLI "
                "as the tested client.")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="apo271r7-e2e-"))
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

    def tearDown(self):
        proc = getattr(self, "fake_model_proc", None)
        if proc and proc.poll() is None:
            proc.terminate()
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
            {"window_start": now, "window_end": now + 600.0},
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

    # -- one REAL codex session --------------------------------------------

    def real_codex_session(self, sid: str, body_file: Path,
                           tag: str) -> dict:
        self.session_no += 1
        model_log = self.tmp / ("model-%s.log" % tag)
        self.fake_model_proc = subprocess.Popen(
            [sys.executable, str(FAKE_MODEL), str(model_log)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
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
        env["APO271_ENTRY"] = str(CLI)
        env["APO271_STATE_DIR"] = str(self.state_dir)
        env["APO271_SAMPLE_ID"] = sid
        env["APO271_TARGET"] = "echo-instant"
        env["APO271_BODY_FILE"] = str(body_file)
        env["APO271_API_KEY"] = SYNTH_API_KEY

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
        agent_msgs = [e["item"]["text"] for e in events
                      if e.get("type") == "item.completed"
                      and e.get("item", {}).get("type") == "agent_message"]
        turn_completed = any(e.get("type") == "turn.completed"
                             for e in events)

        model_events = []
        for line in model_log.read_text(encoding="utf-8").splitlines():
            try:
                model_events.append(json.loads(line))
            except ValueError:
                continue
        requests = [e for e in model_events if "sha256" in e]
        tool_lists = [e for e in model_events if "tool_names" in e]

        mcp_calls = []
        if mcp_log.exists():
            for line in mcp_log.read_text(encoding="utf-8").splitlines():
                try:
                    mcp_calls.append(json.loads(line))
                except ValueError:
                    continue
        tool_calls = [c for c in mcp_calls if c.get("event") == "tool_call"]
        self.assertGreaterEqual(len(tool_calls), 1,
                                "MCP server saw no skill_view tool_call; "
                                "mcp log: %r" % (mcp_calls,))
        receipt = tool_calls[0]["receipt"]
        return {
            "sid": sid,
            "codex_rc": proc.returncode,
            "codex_stderr_tail": proc.stderr[-2000:] if proc.stderr else "",
            "turn_completed": turn_completed,
            "agent_messages": agent_msgs,
            "call_id": CALL_ID,
            "tool_receipt": receipt,
            "mcp_calls": [json.dumps(c, sort_keys=True) for c in mcp_calls],
            "model_requests_sha256": [r["sha256"] for r in requests],
            "model_request_lens": [r["len"] for r in requests],
            "tools_offered": tool_lists[0]["tool_names"] if tool_lists else [],
            "upstream_requests_seen": len(self.upstream.requests_seen),
            "events_file": str(events_file),
            "mcp_log_path": str(mcp_log),
            "model_log_path": str(model_log),
        }

    def archive(self, tag: str, payload: dict) -> Path:
        path = self.tmp / ("archive-%s.json" % tag)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1,
                                   sort_keys=True), encoding="utf-8")
        return path

    # -- cases ---------------------------------------------------------------

    @case
    def test_00_frozen_files_byte_identical(self):
        """Reviewed core + fixtures unchanged before the real client runs."""
        for name, want in FROZEN_SHA256.items():
            got = sha256_hex((HERE / name).read_bytes())
            self.assertEqual(got, want,
                             "%s changed: %s != %s" % (name, got, want))

    @case
    def test_01_real_codex_skill_view_counts_in_r6_ledger(self):
        """a-d: one real codex session; skill_view tool result enters the
        same session's next generation request; R6 ledger counts the
        forward; the loopback upstream is hit exactly once."""
        info = self.host_provision(0)
        sid = info["sid"]
        body_file = self.tmp / ("%s.body" % sid)
        body_file.write_bytes(info["body"])
        res = self.real_codex_session(sid, body_file, "s1")

        # (a) the session really completed
        self.assertTrue(res["turn_completed"],
                        "codex turn did not complete: %r"
                        % (res["agent_messages"],))
        # the fake model offered the namespaced tool to the client
        self.assertIn("s1_evidence", res["tools_offered"])

        # (b) tool result entered the SAME session's next generation request:
        # the fake model echoes the function_call_output verbatim in the
        # final message; the receipt's request_id + body_sha256 must appear
        # there (witness of the full chain request1 -> tool -> request2).
        self.assertGreaterEqual(len(res["model_requests_sha256"]), 2,
                                "expected >=2 generation requests")
        rcpt = res["tool_receipt"]
        final_msgs = [m for m in res["agent_messages"]
                      if "APO271-FINAL" in m]
        self.assertEqual(len(final_msgs), 1,
                         "expected exactly one final message; "
                         "agent_messages=%r" % (res["agent_messages"],))
        self.assertIn(rcpt["request_id"], final_msgs[0],
                      "receipt request_id missing from final message: %r"
                      % final_msgs[0])
        self.assertIn(rcpt["body_sha256"], final_msgs[0],
                      "receipt body_sha256 missing from final message: %r"
                      % final_msgs[0])

        # (c) R6 ledger counted the forward
        self.assertEqual(rcpt["result"], "ok")
        self.assertTrue(rcpt["forwarded"])
        self.assertTrue(rcpt["upstream_called"])
        self.assertEqual(rcpt["shared_remaining_after"], TOTAL_CAP - 1)
        self.assertEqual(rcpt["body_sha256"], sha256_hex(info["body"]))
        # loopback upstream's own log: exactly one real HTTP hit
        self.assertEqual(len(self.upstream.requests_seen), 1)

        # (d) archive the chain
        self.archive("chain", res)
        print("  chain: req1=%s.. req2=%s.. call_id=%s upstream=1"
              % (res["model_requests_sha256"][0][:12],
                 res["model_requests_sha256"][1][:12], res["call_id"]))

    @case
    def test_02_replay_via_second_real_session_refused(self):
        """e: a second REAL codex session sending the same sample body is
        refused (rejected_replay), zero upstream, zero budget."""
        info = self.host_provision(0)
        sid = info["sid"]
        body_file = self.tmp / ("%s.body" % sid)
        body_file.write_bytes(info["body"])
        res1 = self.real_codex_session(sid, body_file, "r1")
        self.assertEqual(res1["tool_receipt"]["result"], "ok")
        self.assertEqual(len(self.upstream.requests_seen), 1)

        res2 = self.real_codex_session(sid, body_file, "r2")
        rcpt = res2["tool_receipt"]
        self.assertEqual(rcpt["result"], "rejected_replay")
        self.assertFalse(rcpt["forwarded"])
        self.assertFalse(rcpt["upstream_called"])
        self.assertEqual(rcpt["shared_remaining_after"], TOTAL_CAP - 1)
        self.assertEqual(len(self.upstream.requests_seen), 1,
                         "replay must not touch the upstream")
        self.archive("replay", res2)

    @case
    def test_03_unregistered_body_refused_as_mismatch(self):
        """A body the host never bound is refused before budget and upstream,
        driven through the real client."""
        info = self.host_provision(1)
        sid = info["sid"]
        rogue = self.tmp / "rogue.body"
        rogue.write_bytes(b"SYNTH-ROGUE-BODY never registered\n")
        res = self.real_codex_session(sid, rogue, "m")
        rcpt = res["tool_receipt"]
        self.assertEqual(rcpt["result"], "rejected_mismatch")
        self.assertFalse(rcpt["forwarded"])
        self.assertFalse(rcpt["upstream_called"])
        self.assertEqual(rcpt["shared_remaining_after"], TOTAL_CAP)
        self.assertEqual(len(self.upstream.requests_seen), 0)
        self.archive("mismatch", res)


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
    print("Ran %d tests" % total)
    print("")
    print("OK" if failures == 0 else "FAILED (failures=%d)" % failures)
    print("---- APO-271 R7 summary ----")
    print("baseline: %s  prev_delivery: %s" % (BASELINE_COMMIT,
                                               PREV_DELIVERY_COMMIT))
    print("directive: %s" % DIRECTIVE_COMMENT_ID)
    print("cases: %d  pass: %d  fail: %d  errors: 0"
          % (total, passed, failures))
    print("codex_version: %s" % codex_version())
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
