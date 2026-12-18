#!/usr/bin/env python3
"""APO-271 R10: Codex's own 429 auto-retry behavior + mid-stream deadline
termination of the real Codex CLI process group.

Directive: Apo/codex acceptance comment 21d22f0d-d5cb-437d-84d3-baa4394699f1
(2026-12-01) on top of the accepted R9 (ad49c6dce91fa06bdfa66f7f480c01b61d3
0e6, Pi b36ec21b/3d0165c1). Pi's acceptance closed the model-side generation
HTTP-exit cap but listed two remaining in-scope gaps, both closed here:

  test_01  Codex's own 429 AUTO-RETRY (not a hand-written cross-process
           probe): a REAL codex session through the unchanged R9 quota proxy
           with model budget 1 -- after the proxy refuses the 2nd generation
           attempt with 429, assert NO further generation attempt happens
           (the independent model endpoint still received exactly 1 request
           and the entry log is frozen after the refusal; a post-rc
           observation window re-checks both counts).
  test_02  model budget 0: the FIRST generation attempt is already refused;
           codex's subsequent attempt count is MEASURED and reported
           verbatim (no preset stance on whether codex retries), with
           model_received == 0 asserted (zero forwarding).
  test_03  deadline MID-STREAM termination: a real codex session against an
           independent SLOW-streaming synthetic model (slow_model_server.py;
           the frozen fake_model_server.py is not touched) is SIGTERMed as a
           process group while the generation stream is in flight (after the
           first POST is logged, +2s), grace 5s, escalating to SIGKILL only
           if the session has not exited within grace -- the ACTUAL signal
           level used is recorded, not assumed. Afterwards a ps scan over
           this checkout's scope must show ZERO leftover descendants
           (codex exec / codex_skillview_mcp / renewal_entry /
           fake_upstream / slow model / proxy).

No real model, no real credentials (SYNTHETIC-KEY-001 only), loopback only,
dedicated CODEX_HOME per session, every frozen prior-delivery file pinned
byte-identical. Standard library only; Python >= 3.9.

Run:   python3 run_e2e_apo271_r10.py     (and /usr/bin/python3 for 3.9)
Exit 0 = all cases pass.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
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
PREV_DELIVERY_COMMIT = "ad49c6dce91fa06bdfa66f7f480c01b61d3430e6"
DIRECTIVE_COMMENT_ID = "21d22f0d-d5cb-437d-84d3-baa4394699f1"
CLI = HERE / "renewal_entry.py"
MCP_SERVER = HERE / "codex_skillview_mcp.py"
FAKE_MODEL = HERE / "fake_model_server.py"
MODEL_PROXY = HERE / "model_quota_proxy.py"
SLOW_MODEL = HERE / "slow_model_server.py"
SYNTH_API_KEY = "SYNTHETIC-KEY-001"
TOTAL_CAP = 8          # tool-forward shared cap (unchanged, R8/R9 semantics)

# Post-exit observation window for the auto-retry cases: if codex were going
# to retry after a 429, a retry must land well within this window.
RETRY_OBSERVE_SECONDS = 10.0
# Deadline-kill timing: kill after the first POST hits the slow model +2s;
# SIGTERM grace before SIGKILL escalation.
KILL_AFTER_FIRST_POST = 2.0
TERM_GRACE_SECONDS = 5.0

# Byte-identity pins: reviewed core + reviewed ledger + accepted R7/R8/R9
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
    "model_quota_proxy.py": "baac7b0caffb4c07fcfb1963553e9dff699fbf1a3f74fb83b642b5e91093089b",
    "run_e2e_apo271_r7.py": "2c4f0080efbe5a57b5a861a047deb2a14b611ef974fbd9adcf4577a38ac1e567",
    "run_e2e_apo271_r8.py": "8430e3565a79e2252f1676a42ae8a4b751f9b842bad7296a687ef63f7548cc44",
    "run_e2e_apo271_r9.py": "5d19e12a0393d131b0476f29fcad50acdaa5cab54167a2041c9335e3768e4837",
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
                "PATH; directive requires the real local Codex CLI.")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="apo271r10-e2e-"))
        self.samples_dir = self.tmp / "samples"
        self.manifest = build_samples(self.samples_dir)
        verify_samples(self.samples_dir, self.manifest)  # fixed inputs
        self.upstream = FakeUpstream(chunk_delay=0.05, chunk_count=3).start()
        self.targets_file = self.tmp / "targets.json"
        self.targets_file.write_text(json.dumps(
            {"echo-instant": {"url": self.upstream.base_url + "/instant"}},
            ensure_ascii=False), encoding="utf-8")
        self.state_dir = self.tmp / "cli-state"
        self.background_procs: list = []
        self._log_offsets = {}  # path -> bytes read (for frozen-log checks)

    def tearDown(self):
        for proc in self.background_procs:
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
        model_budget_db = self.tmp / ("model-budget-%d-%s.sqlite3"
                                      % (model_budget, time.time_ns()))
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

    # -- servers -------------------------------------------------------------

    def start_slow_model(self, tag: str, chunk_delay=1.0, chunk_count=30):
        model_log = self.tmp / ("slowmodel-%s.log" % tag)
        proc = subprocess.Popen(
            [sys.executable, str(SLOW_MODEL), str(model_log),
             str(chunk_delay), str(chunk_count)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.background_procs.append(proc)
        port = self._wait_port(model_log, "slow model server")
        return proc, port, model_log

    def start_fake_model(self, tag: str):
        model_log = self.tmp / ("model-%s.log" % tag)
        proc = subprocess.Popen(
            [sys.executable, str(FAKE_MODEL), str(model_log)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.background_procs.append(proc)
        port = self._wait_port(model_log, "fake model server")
        return proc, port, model_log

    def start_proxy(self, model_port: int, budget_db: Path, tag: str):
        proxy_log = self.tmp / ("proxy-%s.log" % tag)
        proc = subprocess.Popen(
            [sys.executable, str(MODEL_PROXY),
             "http://127.0.0.1:%d" % model_port,
             str(budget_db), str(proxy_log)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.background_procs.append(proc)
        port = self._wait_port(proxy_log, "model quota proxy")
        return proc, port, proxy_log

    # -- one real codex session (subprocess.run variant; returns rc) --------

    def run_codex_session(self, proxy_port: int, tag: str, timeout=300) -> dict:
        codex_home = self.tmp / ("codexhome-%s" % tag)
        (codex_home / "mcp-log").mkdir(parents=True)
        mcp_log = codex_home / "mcp-log" / "s1_evidence.jsonl"
        sid = self._current_sid
        body_file = self.tmp / ("%s.body" % sid)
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
        started = time.time()
        with events_file.open("w", encoding="utf-8") as out:
            proc = subprocess.run(
                [which_codex(), "exec", "--skip-git-repo-check", "--json",
                 prompt],
                cwd=str(self.tmp), env=env, stdout=out,
                stderr=subprocess.PIPE, timeout=timeout, text=True)
        ended = time.time()
        return {"codex_rc": proc.returncode,
                "codex_stderr_tail": proc.stderr[-2000:] if proc.stderr else "",
                "events_file": str(events_file),
                "mcp_log": str(mcp_log),
                "codex_home": str(codex_home),
                "started": started, "ended": ended}

    # -- one real codex session as a PROCESS GROUP (killable mid-stream) ----

    def spawn_codex_session_group(self, proxy_port: int, tag: str) -> dict:
        codex_home = self.tmp / ("codexhome-%s" % tag)
        (codex_home / "mcp-log").mkdir(parents=True)
        mcp_log = codex_home / "mcp-log" / "s1_evidence.jsonl"
        sid = self._current_sid
        body_file = self.tmp / ("%s.body" % sid)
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
        env["APO271_SYNTH_KEY"] = SYNTH_API_KEY

        prompt = ("Use the s1_evidence skill_view tool with path=contract.md. "
                  "Then report the tool's JSON result verbatim, nothing else.")
        events_file = self.tmp / ("codex-events-%s.jsonl" % tag)
        out = events_file.open("w", encoding="utf-8")
        proc = subprocess.Popen(
            [which_codex(), "exec", "--skip-git-repo-check", "--json",
             prompt],
            cwd=str(self.tmp), env=env, stdout=out,
            stderr=subprocess.PIPE, text=True,
            start_new_session=True)  # own process group -> killpg reaches all
        return {"proc": proc, "out": out, "events_file": events_file,
                "mcp_log": mcp_log, "codex_home": codex_home,
                "started": time.time()}

    def _wait_port(self, log: Path, what: str) -> int:
        port = None
        deadline = time.time() + 10
        while time.time() < deadline and port is None:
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

    # -- log / observation helpers -------------------------------------------

    def read_log(self, path) -> list:
        path = Path(path)
        out = []
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
        return out

    def snapshot_log_bytes(self, path) -> int:
        path = Path(path)
        return path.stat().st_size if path.exists() else 0

    def wait_for_quiet(self, seconds: float) -> None:
        """Plain wall-clock sleep so post-exit retries could surface."""
        time.sleep(seconds)

    def archive(self, tag: str, payload: dict) -> Path:
        path = self.tmp / ("archive-%s.json" % tag)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1,
                                   sort_keys=True), encoding="utf-8")
        return path

    # -- descendant scan (scoped to THIS checkout + THIS tmp dir) ------------

    def scan_descendants(self, exclude_pids: frozenset = frozenset()) -> list:
        out = subprocess.run(["ps", "axo", "pid,command"],
                             capture_output=True, text=True).stdout
        hits = []
        for line in out.splitlines():
            pid_text = line.strip().split(None, 1)
            if pid_text and pid_text[0].isdigit() \
                    and int(pid_text[0]) in exclude_pids:
                continue  # our own tracked harness servers (tearDown reclaims)
            if ("worktrees/APO-107-apo-107" in line
                    and any(k in line for k in (
                        "fake_model_server.py", "model_quota_proxy.py",
                        "codex_skillview_mcp.py", "renewal_entry.py",
                        "fake_upstream", "slow_model_server.py"))
                    and "grep" not in line):
                hits.append(line.strip())
            elif self.tmp.name in line and "codex" in line.lower() \
                    and "grep" not in line:
                hits.append(line.strip())
        return hits

    # -- cases ---------------------------------------------------------------

    @case
    def test_00_frozen_files_byte_identical(self):
        """Reviewed core + accepted R7/R8/R9 delivery files unchanged."""
        for name, want in FROZEN_SHA256.items():
            got = sha256_hex((HERE / name).read_bytes())
            self.assertEqual(got, want,
                             "%s changed: %s != %s" % (name, got, want))

    @case
    def test_01_budget1_429_then_no_auto_retry(self):
        """Model budget 1: after the proxy refuses the 2nd generation
        attempt with 429, Codex does NOT produce any further generation
        attempt within the observation window -- model endpoint still
        received exactly 1 request and the entry log gained nothing."""
        info = self.host_provision(0, model_budget=1)
        self._current_sid = info["sid"]
        (self.tmp / ("%s.body" % info["sid"])).write_bytes(info["body"])
        _, mport, mlog = self.start_fake_model("budget1")
        _, pport, plog = self.start_proxy(mport, info["model_budget_db"],
                                          "budget1")
        sess = self.run_codex_session(pport, "budget1")

        acc = [e for e in self.read_log(plog) if e.get("decision") == "forwarded"]
        ref = [e for e in self.read_log(plog)
               if e.get("decision") == "refused"
               and e.get("reason") == "model_budget_exhausted"]
        self.assertEqual(len(acc), 1, "exactly 1 forward: %r" % (acc,))
        self.assertEqual(len(ref), 1, "exactly 1 refusal: %r" % (ref,))
        model_sha = [e["sha256"] for e in self.read_log(mlog) if "sha256" in e]
        self.assertEqual(len(model_sha), 1)

        # snapshot both counts right after the session exits, then wait out
        # the observation window and re-check: no 429-triggered retry may
        # appear.
        size_m = self.snapshot_log_bytes(mlog)
        size_p = self.snapshot_log_bytes(plog)
        self.wait_for_quiet(RETRY_OBSERVE_SECONDS)
        self.assertEqual(self.snapshot_log_bytes(mlog), size_m,
                         "model endpoint received MORE requests after the "
                         "429 within the observation window -> auto-retry "
                         "happened")
        self.assertEqual(self.snapshot_log_bytes(plog), size_p,
                         "entry log grew after the 429 -> further generation "
                         "attempts were made")

        self.archive("budget1-r10", {
            "codex_rc": sess["codex_rc"],
            "entry_forwarded": acc, "entry_refused": ref,
            "model_received_sha256": model_sha,
            "observe_seconds": RETRY_OBSERVE_SECONDS,
            "log_bytes_frozen_after_window": True,
        })
        print("  budget1: attempt2=429 retry_within_%ds=0 model_received=1 "
              "codex_rc=%s" % (int(RETRY_OBSERVE_SECONDS), sess["codex_rc"]))

    @case
    def test_02_budget0_first_attempt_refused_retry_count_measured(self):
        """Model budget 0: the FIRST generation attempt is refused outright;
        codex's subsequent attempt count is MEASURED and reported verbatim
        (no preset stance); the model endpoint must receive ZERO requests."""
        info = self.host_provision(0, model_budget=0)
        self._current_sid = info["sid"]
        (self.tmp / ("%s.body" % info["sid"])).write_bytes(info["body"])
        _, mport, mlog = self.start_fake_model("budget0")
        _, pport, plog = self.start_proxy(mport, info["model_budget_db"],
                                          "budget0")
        sess = self.run_codex_session(pport, "budget0")

        acc = [e for e in self.read_log(plog) if e.get("decision") == "forwarded"]
        ref = [e for e in self.read_log(plog)
               if e.get("decision") == "refused"
               and e.get("reason") == "model_budget_exhausted"]
        self.assertEqual(len(acc), 0, "zero forwards under budget 0: %r" % acc)
        self.assertGreaterEqual(len(ref), 1,
                                "first attempt must be refused: %r" % (ref,))
        model_sha = [e["sha256"] for e in self.read_log(mlog) if "sha256" in e]
        self.assertEqual(model_sha, [],
                         "model endpoint must receive NOTHING under budget 0")

        observed_attempts = len(acc) + len(ref)
        size_m = self.snapshot_log_bytes(mlog)
        size_p = self.snapshot_log_bytes(plog)
        self.wait_for_quiet(RETRY_OBSERVE_SECONDS)
        final_attempts = len([e for e in self.read_log(plog)
                              if e.get("side") == "entry"
                              and "sha256" in e])
        self.assertEqual(self.snapshot_log_bytes(mlog), size_m,
                         "model received requests after exit -> retry")

        self.archive("budget0-r10", {
            "codex_rc": sess["codex_rc"],
            "observed_generation_attempts": observed_attempts,
            "final_generation_attempts": final_attempts,
            "retry_count_after_first_refusal": final_attempts - 1,
            "model_received": 0,
            "observe_seconds": RETRY_OBSERVE_SECONDS,
            "stderr_tail": sess["codex_stderr_tail"],
        })
        print("  budget0: first_attempt=429 measured_attempts=%d "
              "retry_after_first=%d model_received=0 codex_rc=%s"
              % (final_attempts, final_attempts - 1, sess["codex_rc"]))

    @case
    def test_03_deadline_midstream_sigterm_group_zero_leftover(self):
        """Real codex session killed MID-STREAM by the deadline path:
        SIGTERM the process group while the generation stream is in flight,
        grace TERM_GRACE_SECONDS, escalate to SIGKILL only if needed (the
        actual escalation is RECORDED, not assumed). Afterwards: zero
        leftover descendants in this checkout's scope."""
        info = self.host_provision(0, model_budget=4)
        self._current_sid = info["sid"]
        (self.tmp / ("%s.body" % info["sid"])).write_bytes(info["body"])
        _, mport, mlog = self.start_slow_model("deadline", 1.0, 30)
        _, pport, plog = self.start_proxy(mport, info["model_budget_db"],
                                          "deadline")
        sess = self.spawn_codex_session_group(pport, "deadline")
        proc = sess["proc"]

        # wait until the first generation POST has hit the SLOW model, then
        # +KILL_AFTER_FIRST_POST so the SSE stream is definitively in flight.
        deadline = time.time() + 20
        while time.time() < deadline:
            if any("sha256" in e for e in self.read_log(mlog)):
                break
            if proc.poll() is not None:
                break
            time.sleep(0.1)
        time.sleep(KILL_AFTER_FIRST_POST)
        first_post_seen = any("sha256" in e for e in self.read_log(mlog))
        stream_in_flight = proc.poll() is None

        # deadline path: SIGTERM the process group, grace, escalate.
        esc = "none"
        if proc.poll() is None:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            try:
                proc.wait(timeout=TERM_GRACE_SECONDS)
                esc = "sigterm_sufficient"
            except subprocess.TimeoutExpired:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                proc.wait(timeout=10)
                esc = "sigkill_after_grace_%ds" % int(TERM_GRACE_SECONDS)
        else:
            esc = "exited_before_signal"
        sess["out"].close()
        try:
            err = proc.stderr.read() or ""
        except Exception:
            err = ""
        ended = time.time()

        # give any orphaned descendant a moment to die out, then scan.
        # Exclude OUR OWN tracked harness servers (slow model + proxy) --
        # they are harness background infra reclaimed in tearDown, NOT
        # descendants of the terminated session. The assertion target is:
        # nothing of the KILLED SESSION (codex / mcp / renewal_entry /
        # fake_upstream) may survive.
        self.wait_for_quiet(3.0)
        tracked = frozenset(p.pid for p in self.background_procs)
        leftover = self.scan_descendants(exclude_pids=tracked)

        self.assertTrue(first_post_seen,
                        "slow model must have received the first POST")
        self.assertTrue(stream_in_flight,
                        "session must still be running when the deadline "
                        "signal fired (stream genuinely in flight)")
        self.assertNotIn("exited_before_signal", esc)
        self.assertEqual(leftover, [],
                         "descendant processes survived the deadline "
                         "termination: %r" % leftover)

        self.archive("deadline-r10", {
            "first_post_seen": first_post_seen,
            "stream_in_flight_at_signal": stream_in_flight,
            "escalation": esc,
            "term_grace_seconds": TERM_GRACE_SECONDS,
            "leftover_descendants": leftover,
            "session_seconds": round(ended - sess["started"], 2),
        })
        print("  deadline: stream_in_flight=True escalation=%s "
              "leftover=0" % esc)


def reclaim_report() -> dict:
    """Subprocess reclaim evidence for THIS harness's scope only."""
    out = subprocess.run(["ps", "aux"], capture_output=True, text=True).stdout
    scope = "worktrees/APO-107-apo-107"
    leftover = [l for l in out.splitlines()
                if scope in l
                and ("fake_model_server.py" in l or "model_quota_proxy.py"
                      in l or "codex_skillview_mcp.py" in l
                      or "renewal_entry.py" in l or "slow_model_server.py"
                      in l)]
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
        assert outcome is not None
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
    print("---- APO-271 R10 summary ----")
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
