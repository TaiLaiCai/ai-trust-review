#!/usr/bin/env python3
"""APO-271 R11: mid-stream deadline acceptance run THROUGH the deliverable
host launch entry (launch_entry.py) -- verbatim scenario, no new stop logic.

Directive: Sand/桌面控制端 comment f5505d9b-531d-47a6-aa0a-8a527ea8ffde
(2026-12-01) on top of accepted R10 (50d673da76b80e0bdcc8e9f63800129ea9ec58f7,
Pi e6a0f7b0). The proven per-run time-limited stop (process-group SIGTERM ->
grace -> SIGKILL-only-if-alive, escalation level RECORDED) previously lived
inside run_e2e_apo271_r10.py test_03; it is now wired into the deliverable
host launch entry launch_entry.py, and THIS harness runs the SAME local
mid-stream expiry acceptance through that entry once:

  test_00  frozen files byte-identical (reviewed core + ledger + R6-R10
           delivery files + the new entry's own R10 logic source untouched).
  test_01  real codex session launched BY launch_entry.py against the slow
           streaming synthetic model (same provisioning, same prompt, same
           model_quota_proxy / renewal_entry / codex_skillview_mcp chain as
           R10 test_03). The entry's ONLY stop condition is the per-run
           wall clock (--runtime-seconds). Timing derivation (documented, no
           probe): first generation POST lands ~2-4s after launch (R10
           measured); the slow model keeps the final-message stream open for
           SLOW_CHUNK_COUNT x SLOW_CHUNK_DELAY ~= 60s, so a 12s per-run limit
           expires strictly while the stream is in flight. Assertions:
           entry report outcome=time_limited_stop / runtime_exceeded=true /
           escalation level recorded and in the proven set; slow model
           received the POSTs (stream genuinely started); the killed
           session's descendants (codex / MCP / renewal_entry / fake_upstream)
           are ZERO in this checkout's scope; two UNRELATED bystander
           processes spawned before the run are still alive afterwards.
  test_02  entry usage guard: missing --runtime-seconds is refused (exit 2)
           and --help exits 0 -- the entry is independently callable.

429 auto-retry conclusion ARCHIVED as-is (codex-cli 0.171.0, this synthetic
429 body shape: no auto-retry within 10s, measured at budget 0/1 in R10) --
NOT re-run, per directive ("不为制造重试重复运行").

No real model, no real credentials (SYNTHETIC-KEY-001 only), loopback only,
dedicated CODEX_HOME per session, every frozen prior-delivery file pinned
byte-identical. Standard library only; Python >= 3.9.

Run:   python3 run_e2e_apo271_r11.py     (and /usr/bin/python3 for 3.9)
Exit 0 = all cases pass.
"""
from __future__ import annotations

import json
import hashlib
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
PREV_DELIVERY_COMMIT = "50d673da76b80e0bdcc8e9f63800129ea9ec58f7"
DIRECTIVE_COMMENT_ID = "f5505d9b-531d-47a6-aa0a-8a527ea8ffde"
CLI = HERE / "renewal_entry.py"
MCP_SERVER = HERE / "codex_skillview_mcp.py"
MODEL_PROXY = HERE / "model_quota_proxy.py"
SLOW_MODEL = HERE / "slow_model_server.py"
LAUNCH_ENTRY = HERE / "launch_entry.py"
SYNTH_API_KEY = "SYNTHETIC-KEY-001"
TOTAL_CAP = 8          # tool-forward shared cap (unchanged semantics)

# Per-run limit for the mid-stream expiry case. Derivation (no probing):
# first POST lands ~2-4s after launch; slow stream stays open ~60s
# (60 chunks x 1.0s); 12s expires strictly mid-stream.
RUNTIME_LIMIT_SECONDS = 12.0
SLOW_CHUNK_DELAY = 1.0
SLOW_CHUNK_COUNT = 60
# R10-proven SIGTERM grace, verbatim.
TERM_GRACE_SECONDS = 5.0

# Byte-identity pins: reviewed core + reviewed ledger + accepted R6-R10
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
    "slow_model_server.py": "c5a830abb23fbc12d102cf156c90aac5b281df29a7f613be3cc7d71b972f5f46",
    "run_e2e_apo271_r6.py": "e88b9f24deb81b2bd6996a1c478eb489d61765791aa6b2ff5046e8aeea94d3fa",
    "run_e2e_apo271_r7.py": "2c4f0080efbe5a57b5a861a047deb2a14b611ef974fbd9adcf4577a38ac1e567",
    "run_e2e_apo271_r8.py": "8430e3565a79e2252f1676a42ae8a4b751f9b842bad7296a687ef63f7548cc44",
    "run_e2e_apo271_r9.py": "5d19e12a0393d131b0476f29fcad50acdaa5cab54167a2041c9335e3768e4837",
    "run_e2e_apo271_r10.py": "1117d857e83f2774be6b9fe8eea7f0f37e530e29ae97ec5c91f5b32017d6cfe1",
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
        self.tmp = Path(tempfile.mkdtemp(prefix="apo271r11-e2e-"))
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
        self.bystanders: list = []

    def tearDown(self):
        # pid-level SIGTERM only: killpg on a non-new-session child would hit
        # the harness's own process group (the harness must not kill itself).
        for proc in self.bystanders + self.background_procs:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        self.upstream.stop()
        if os.environ.get("APO271_R11_KEEP"):
            print("KEEP: preserving %s" % self.tmp)
            return
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- host provisioning (trusted bindings; the CLI has no bind path) ----
    # Verbatim R10 host_provision (sample 0, model_budget parameterized).

    def host_provision(self, model_budget: int) -> dict:
        sample = self.manifest["samples"][0]
        sid = sample["name"]
        body = (self.samples_dir / sid).read_bytes()
        seed = ("apo271-synth-%s" % sid).encode("ascii")
        renewal = ("SYNTH-RENEWAL-%03d-%s\n" % (
            0,
            hashlib.sha256(seed + b"|renewal").hexdigest())
        ).encode("utf-8")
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
        return {"sid": sid, "body": body,
                "model_budget_db": model_budget_db}

    # -- servers -------------------------------------------------------------

    def start_slow_model(self):
        model_log = self.tmp / "slowmodel.log"
        proc = subprocess.Popen(
            [sys.executable, str(SLOW_MODEL), str(model_log),
             str(SLOW_CHUNK_DELAY), str(SLOW_CHUNK_COUNT)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.background_procs.append(proc)
        port = self._wait_port(model_log, "slow model server")
        return proc, port, model_log

    def start_proxy(self, model_port: int, budget_db: Path):
        proxy_log = self.tmp / "proxy.log"
        proc = subprocess.Popen(
            [sys.executable, str(MODEL_PROXY),
             "http://127.0.0.1:%d" % model_port,
             str(budget_db), str(proxy_log)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.background_procs.append(proc)
        port = self._wait_port(proxy_log, "model quota proxy")
        return proc, port, proxy_log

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
        assert port is not None
        return int(port)

    # -- codex home for the entry-launched session (caller-side config) -----

    def write_codex_home(self, tag: str, proxy_port: int, sid: str) -> Path:
        codex_home = self.tmp / ("codexhome-%s" % tag)
        (codex_home / "mcp-log").mkdir(parents=True)
        mcp_log = codex_home / "mcp-log" / "s1_evidence.jsonl"
        body_file = self.tmp / ("%s.body" % sid)
        body_file.write_bytes((self.samples_dir / sid).read_bytes())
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
        return codex_home

    # -- log helpers ----------------------------------------------------------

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

    def archive(self, tag: str, payload: dict) -> Path:
        path = self.tmp / ("archive-%s.json" % tag)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1,
                                   sort_keys=True), encoding="utf-8")
        return path

    def spawn_bystanders(self) -> list:
        """Two UNRELATED processes that must survive the time-limited stop."""
        procs = []
        for i in range(2):
            p = subprocess.Popen(
                ["/bin/sh", "-c", "sleep 120"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True)
            procs.append(p)
        self.bystanders.extend(procs)
        time.sleep(0.3)
        return procs

    # -- descendant scan (scoped to THIS checkout + THIS tmp dir) ------------

    def scan_leftovers(self, exclude_pids: frozenset) -> list:
        out = subprocess.run(["ps", "axo", "pid,command"],
                             capture_output=True, text=True).stdout
        hits = []
        for line in out.splitlines():
            pid_text = line.strip().split(None, 1)
            if pid_text and pid_text[0].isdigit() \
                    and int(pid_text[0]) in exclude_pids:
                continue
            if ("worktrees/APO-107-apo-107" in line
                    and any(k in line for k in (
                        "fake_model_server.py", "model_quota_proxy.py",
                        "codex_skillview_mcp.py", "renewal_entry.py",
                        "fake_upstream", "slow_model_server.py",
                        "launch_entry.py"))
                    and "grep" not in line):
                hits.append(line.strip())
            elif self.tmp.name in line and "codex" in line.lower() \
                    and "grep" not in line:
                hits.append(line.strip())
        return hits

    # -- cases ---------------------------------------------------------------

    @case
    def test_00_frozen_files_byte_identical(self):
        """Reviewed core + accepted R6-R10 delivery files unchanged."""
        for name, want in FROZEN_SHA256.items():
            got = sha256_hex((HERE / name).read_bytes())
            self.assertEqual(got, want,
                             "%s changed: %s != %s" % (name, got, want))

    @case
    def test_01_midstream_expiry_via_launch_entry(self):
        """One real codex session launched BY launch_entry.py; the entry's
        per-run wall clock is the ONLY stop condition; expiry lands
        mid-stream; stream closed, session descendants zero, bystanders
        alive."""
        info = self.host_provision(model_budget=4)
        sid = info["sid"]
        _, mport, mlog = self.start_slow_model()
        _, pport, _ = self.start_proxy(mport, info["model_budget_db"])
        codex_home = self.write_codex_home("deadline", pport, sid)
        events_file = self.tmp / "codex-events-r11.jsonl"

        bystanders = self.spawn_bystanders()

        # The entry transparently passes the host env through to the codex
        # session; the synthetic key must therefore be in OUR environment
        # (R10 injected it per-session in run_codex_session; the entry holds
        # no secrets itself).
        env_backup = os.environ.get("APO271_SYNTH_KEY")
        os.environ["APO271_SYNTH_KEY"] = SYNTH_API_KEY
        launched = time.time()
        entry = subprocess.run(
            [sys.executable, str(LAUNCH_ENTRY),
             "--codex-home", str(codex_home),
             "--cwd", str(self.tmp),
             "--proxy-port", str(pport),
             "--events-file", str(events_file),
             "--runtime-seconds", str(RUNTIME_LIMIT_SECONDS),
             "--grace-seconds", str(TERM_GRACE_SECONDS)],
            capture_output=True, text=True, timeout=60)
        os.environ.pop("APO271_SYNTH_KEY", None)
        if env_backup is not None:
            os.environ["APO271_SYNTH_KEY"] = env_backup
        entry_elapsed = time.time() - launched
        self.assertEqual(entry.returncode, 3,
                         "entry must report the time-limited stop (rc 3), "
                         "got rc=%s stderr=%s"
                         % (entry.returncode, entry.stderr[-2000:]))
        report = json.loads(entry.stdout.strip().splitlines()[-1])
        self.archive("launch-r11", {
            "entry_report": report,
            "entry_wall_seconds": round(entry_elapsed, 2),
            "runtime_limit": RUNTIME_LIMIT_SECONDS,
            "grace_seconds": TERM_GRACE_SECONDS,
            "429_archive_verbatim": {
                "codex_version": "codex-cli 0.171.0 (R10 measured, NOT re-run)",
                "synthetic_429_shape": "model_quota_proxy 429 "
                                       "model_budget_exhausted body",
                "conclusion": "no auto-retry within 10s observation window "
                              "(budget0 measured_attempts=1, budget1 "
                              "retry_within_10s=0); source: R10 delivery "
                              "50d673d test_01/test_02",
            },
        })

        # entry report semantics: per-run limit fired, level recorded.
        self.assertEqual(report["entry"], "launch_entry.py")
        self.assertEqual(report["outcome"], "time_limited_stop")
        self.assertTrue(report["runtime_exceeded"])
        self.assertGreaterEqual(report["runtime_seconds"],
                                RUNTIME_LIMIT_SECONDS)
        self.assertIn(report["escalation"],
                      ("sigterm_sufficient", "sigkill_after_grace_5s"))
        self.assertNotEqual(report["codex_rc"], 0,
                            "killed session cannot have exited cleanly")

        # stream genuinely started (first POST hit the slow model) and the
        # session was still running at expiry (60s stream > 12s limit).
        posts = [e for e in self.read_log(mlog) if "sha256" in e]
        self.assertGreaterEqual(len(posts), 1,
                                "slow model must have received the first POST")

        # session descendants zero; bystanders alive.
        time.sleep(3.0)  # give orphans a moment to die out (R10 verbatim)
        tracked = frozenset(p.pid for p in self.background_procs)
        leftovers = self.scan_leftovers(exclude_pids=tracked)
        self.assertEqual(leftovers, [],
                         "descendant processes survived the entry's "
                         "time-limited stop: %r" % leftovers)
        alive = [p for p in bystanders if p.poll() is None]
        self.assertEqual(len(alive), 2,
                         "unrelated bystander processes must survive the "
                         "time-limited stop (got %d/2 alive)" % len(alive))

        print("  entry: outcome=%s escalation=%s runtime=%.2fs limit=%ds "
              "posts=%d leftovers=0 bystanders_alive=2 codex_rc=%s"
              % (report["outcome"], report["escalation"],
                 report["runtime_seconds"], int(RUNTIME_LIMIT_SECONDS),
                 len(posts), report["codex_rc"]))

    @case
    def test_02_entry_usage_guard(self):
        """The entry is independently callable: --help exits 0; missing
        --runtime-seconds is refused with exit 2."""
        help_rc = subprocess.run(
            [sys.executable, str(LAUNCH_ENTRY), "--help"],
            capture_output=True, text=True).returncode
        self.assertEqual(help_rc, 0)
        miss = subprocess.run(
            [sys.executable, str(LAUNCH_ENTRY),
             "--codex-home", "/nonexistent"],
            capture_output=True, text=True)
        self.assertEqual(miss.returncode, 2,
                         "missing --runtime-seconds must be refused")
        print("  entry guard: --help rc=0 missing-runtime rc=2")


def reclaim_report() -> dict:
    """Subprocess reclaim evidence for THIS harness's scope only."""
    out = subprocess.run(["ps", "aux"], capture_output=True, text=True).stdout
    scope = "worktrees/APO-107-apo-107"
    leftover = [l for l in out.splitlines()
                if scope in l
                and ("fake_model_server.py" in l or "model_quota_proxy.py"
                      in l or "codex_skillview_mcp.py" in l
                      or "renewal_entry.py" in l or "slow_model_server.py"
                      in l or "launch_entry.py" in l)]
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
    print("---- APO-271 R11 summary ----")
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
