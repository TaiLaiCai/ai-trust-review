#!/usr/bin/env python3
"""APO-271 R12: absolute-window integration evidence (minimal delta on R11).

Directive chain: Pi review f9c9a0b4 (2026-12-01) accepted R11's relative
per-run stop but required the existing absolute-window contract to flow
through the entry: refuse too-early/expired starts, clamp runtime to the
deadline remainder, stop mid-flight on absolute expiry, and prove a restart
cannot extend the window. User directive c3aaa468 (2026-12-01) re-opened
APO-271 with baseline b0e2000 for exactly this minimal reviewable delta.

Cases (each names the gap it closes):

  test_00  frozen files byte-identical (reviewed core + ledger + R6-R10
           deliveries + R11 delivery incl. launch_entry.py untouched).
  test_01  too-early refusal: window state with approved_start in the
           future -> rc 2, refusal_reason=too_early, ZERO codex processes.
  test_02  expired refusal + usage guard: approved_deadline in the past ->
           rc 2, refusal_reason=expired, zero codex; --help rc 0; missing
           --window-state rc 2.
  test_03  runtime clamped to deadline remainder: requested runtime 600s,
           window remaining ~8s -> session admitted, effective limit 8s,
           runtime_clamped=true, stop lands BEFORE the absolute deadline
           (+ recorded grace), slow-model stream genuinely in flight.
  test_04  in-flight ABSOLUTE expiry through the entry with a real codex
           session: window deadline inside the slow stream, runtime request
           600s (so the ABSOLUTE deadline is what fires); stream closed,
           descendants zero, bystanders alive (R11 acceptance semantics,
           now under the window contract).
  test_05  restart cannot extend the window: first session runs to the
           clamped stop; the window state file is byte-unchanged (entry is
           read-only for it); a RESTART invocation (fresh process, same
           state file) is refused expired (or admitted with strictly the
           shrunken remainder) -- the window never renews.

No real model, no real credentials (SYNTHETIC-KEY-001 only), loopback only,
dedicated CODEX_HOME per session, frozen prior-delivery files pinned
byte-identical. Standard library only; Python >= 3.9.

Run:   python3 run_e2e_apo271_r12.py     (and /usr/bin/python3 for 3.9)
Exit 0 = all cases pass.
"""
from __future__ import annotations

import json
import hashlib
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
PREV_DELIVERY_COMMIT = "b0e2000eaea16b3a5e454e7f7a08018bdeacc086"
DIRECTIVE_COMMENT_ID = "c3aaa468-b456-4d99-9c32-84fef05a75b6"
PI_GAP_COMMENT_ID = "f9c9a0b4-708b-43c8-8f01-3df95842fce1"
CLI = HERE / "renewal_entry.py"
MCP_SERVER = HERE / "codex_skillview_mcp.py"
MODEL_PROXY = HERE / "model_quota_proxy.py"
SLOW_MODEL = HERE / "slow_model_server.py"
WINDOW_ENTRY = HERE / "window_launch_entry.py"
R11_ENTRY = HERE / "launch_entry.py"
SYNTH_API_KEY = "SYNTHETIC-KEY-001"
TOTAL_CAP = 8          # tool-forward shared cap (unchanged semantics)

# Slow-stream parameters (R11 verbatim): stream stays open ~60s.
SLOW_CHUNK_DELAY = 1.0
SLOW_CHUNK_COUNT = 60
# R10/R11-proven SIGTERM grace, verbatim.
TERM_GRACE_SECONDS = 5.0

# Byte-identity pins: reviewed core + reviewed ledger + accepted R6-R10
# delivery files + R11 delivery (this round must not move a byte).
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
    "launch_entry.py": "d4d26fce3a046e61361a16c53f7be85035ce98d2d782db15918ea585b33de910",
    "run_e2e_apo271_r11.py": "ad4ecf59fec02e9e5abc597577423e42b33c3920c93cc8d6899120f5e2d33f89",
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
        self.tmp = Path(tempfile.mkdtemp(prefix="apo271r12-e2e-"))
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
        if os.environ.get("APO271_R12_KEEP"):
            print("KEEP: preserving %s" % self.tmp)
            return
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- host provisioning (trusted bindings; the CLI has no bind path) ----
    # Verbatim R11 host_provision (sample 0, model_budget parameterized).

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

    # -- window state helper (host writes it ONCE; entry is read-only) ------

    def write_window_state(self, name: str, start: float,
                           deadline: float) -> Path:
        path = self.tmp / name
        path.write_text(json.dumps(
            {"approved_start": start, "approved_deadline": deadline},
            sort_keys=True), encoding="utf-8")
        return path

    # -- entry invocation helper ----------------------------------------------

    def run_entry(self, window_state: Path, codex_home, runtime: float,
                  events_file=None, grace: float = TERM_GRACE_SECONDS):
        events_file = events_file or (self.tmp / "codex-events-r12.jsonl")
        env_backup = os.environ.get("APO271_SYNTH_KEY")
        os.environ["APO271_SYNTH_KEY"] = SYNTH_API_KEY
        launched = time.time()
        entry = subprocess.run(
            [sys.executable, str(WINDOW_ENTRY),
             "--window-state", str(window_state),
             "--codex-home", str(codex_home),
             "--cwd", str(self.tmp),
             "--proxy-port", "0",  # refusals never use it; sessions get a
                                   # real port only when provisioned below
             "--events-file", str(events_file),
             "--runtime-seconds", str(runtime),
             "--grace-seconds", str(grace)],
            capture_output=True, text=True, timeout=90)
        os.environ.pop("APO271_SYNTH_KEY", None)
        if env_backup is not None:
            os.environ["APO271_SYNTH_KEY"] = env_backup
        return entry, time.time() - launched, events_file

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
                        "launch_entry.py", "window_launch_entry.py"))
                    and "grep" not in line):
                hits.append(line.strip())
            elif self.tmp.name in line and "codex" in line.lower() \
                    and "grep" not in line:
                hits.append(line.strip())
        return hits

    # -- cases ---------------------------------------------------------------

    @case
    def test_00_frozen_files_byte_identical(self):
        """Reviewed core + accepted R6-R11 delivery files unchanged."""
        for name, want in FROZEN_SHA256.items():
            got = sha256_hex((HERE / name).read_bytes())
            self.assertEqual(got, want,
                             "%s changed: %s != %s" % (name, got, want))

    @case
    def test_01_too_early_start_refused_zero_codex(self):
        """approved_start in the future -> refused, no codex process."""
        now = time.time()
        state = self.write_window_state("win-early.json",
                                        now + 30.0, now + 90.0)
        entry, elapsed, _ = self.run_entry(state, str(self.tmp), runtime=60)
        self.assertEqual(entry.returncode, 2,
                         "too-early start must be refused with rc 2")
        report = json.loads(entry.stdout.strip().splitlines()[-1])
        self.assertEqual(report["outcome"], "refused")
        self.assertEqual(report["refusal_reason"], "too_early")
        self.assertGreater(report["seconds_before_start"], 25.0)
        # zero codex processes for this tmp scope
        time.sleep(1.0)
        leftovers = self.scan_leftovers(exclude_pids=frozenset())
        self.assertEqual(leftovers, [],
                         "refused start must not spawn codex: %r" % leftovers)
        self.archive("too-early", {"report": report,
                                   "wall_seconds": round(elapsed, 2)})
        print("  too-early: refused rc=2 reason=too_early codex=0")

    @case
    def test_02_expired_refused_and_usage_guard(self):
        """approved_deadline in the past -> refused; --help rc 0; missing
        --window-state rc 2."""
        now = time.time()
        state = self.write_window_state("win-expired.json",
                                        now - 60.0, now - 5.0)
        entry, _, _ = self.run_entry(state, str(self.tmp), runtime=60)
        self.assertEqual(entry.returncode, 2)
        report = json.loads(entry.stdout.strip().splitlines()[-1])
        self.assertEqual(report["outcome"], "refused")
        self.assertEqual(report["refusal_reason"], "expired")
        self.assertGreater(report["seconds_after_deadline"], 3.0)
        help_rc = subprocess.run(
            [sys.executable, str(WINDOW_ENTRY), "--help"],
            capture_output=True, text=True).returncode
        self.assertEqual(help_rc, 0)
        miss = subprocess.run(
            [sys.executable, str(WINDOW_ENTRY),
             "--codex-home", "/nonexistent"],
            capture_output=True, text=True).returncode
        self.assertEqual(miss, 2, "missing --window-state must be refused")
        self.archive("expired", {"report": report})
        print("  expired: refused rc=2 reason=expired; guard --help rc=0 "
              "missing-state rc=2")

    @case
    def test_03_runtime_clamped_to_deadline_remainder(self):
        """requested runtime 600s, remaining ~8s -> effective 8s; stop lands
        before the absolute deadline; stream genuinely started."""
        info = self.host_provision(model_budget=4)
        sid = info["sid"]
        _, mport, mlog = self.start_slow_model()
        _, pport, _ = self.start_proxy(mport, info["model_budget_db"])
        codex_home = self.write_codex_home("clamp", pport, sid)
        now = time.time()
        state = self.write_window_state("win-clamp.json", now, now + 8.0)
        entry, _, _ = self.run_entry(state, codex_home, runtime=600.0)
        self.assertEqual(entry.returncode, 3,
                         "clamped stop must fire (rc 3), got rc=%s %s"
                         % (entry.returncode, entry.stderr[-1500:]))
        report = json.loads(entry.stdout.strip().splitlines()[-1])
        self.assertEqual(report["outcome"], "time_limited_stop")
        self.assertTrue(report["runtime_clamped"],
                        "runtime 600s vs remaining 8s must be clamped")
        self.assertLessEqual(report["effective_runtime_seconds"], 8.0)
        self.assertGreaterEqual(report["requested_runtime_seconds"], 600.0)
        self.assertLessEqual(report["runtime_seconds"], 8.0 + 1.0)
        # absolute deadline honored: admit + effective <= deadline + grace
        # (SIGTERM at effective, grace only affects escalation, not the
        # stop moment) -- report runtime must not exceed remaining+1s.
        self.assertLessEqual(
            report["runtime_seconds"],
            report["window_remaining_at_admit"] + 1.0)
        posts = [e for e in self.read_log(mlog) if "sha256" in e]
        self.assertGreaterEqual(len(posts), 1,
                                "slow model must have received the POST")
        time.sleep(3.0)
        leftovers = self.scan_leftovers(
            exclude_pids=frozenset(p.pid for p in self.background_procs))
        self.assertEqual(leftovers, [], "descendants must be reclaimed")
        self.archive("clamp", {"report": report, "posts": len(posts)})
        print("  clamp: requested=600s effective=%.2fs clamped=true "
              "runtime=%.2fs posts=%d leftovers=0"
              % (report["effective_runtime_seconds"],
                 report["runtime_seconds"], len(posts)))

    @case
    def test_04_inflight_absolute_expiry_real_codex(self):
        """Real codex session through the entry; runtime request 600s so the
        ABSOLUTE deadline (12s window) is what fires mid-stream; stream
        closed, descendants zero, bystanders alive."""
        info = self.host_provision(model_budget=4)
        sid = info["sid"]
        _, mport, mlog = self.start_slow_model()
        _, pport, _ = self.start_proxy(mport, info["model_budget_db"])
        codex_home = self.write_codex_home("absdeadline", pport, sid)
        events_file = self.tmp / "codex-events-r12-abs.jsonl"
        bystanders = self.spawn_bystanders()
        now = time.time()
        state = self.write_window_state("win-abs.json", now, now + 12.0)
        entry, elapsed, _ = self.run_entry(state, codex_home, runtime=600.0,
                                           events_file=events_file)
        self.assertEqual(entry.returncode, 3,
                         "absolute expiry must fire (rc 3), got rc=%s %s"
                         % (entry.returncode, entry.stderr[-1500:]))
        report = json.loads(entry.stdout.strip().splitlines()[-1])
        self.assertEqual(report["outcome"], "time_limited_stop")
        self.assertTrue(report["runtime_clamped"])
        self.assertLessEqual(report["effective_runtime_seconds"], 12.0)
        self.assertIn(report["escalation"],
                      ("sigterm_sufficient", "sigkill_after_grace_5s"))
        self.assertNotEqual(report["codex_rc"], 0)
        posts = [e for e in self.read_log(mlog) if "sha256" in e]
        self.assertGreaterEqual(len(posts), 1,
                                "stream genuinely started (POST received)")
        time.sleep(3.0)
        tracked = frozenset(p.pid for p in self.background_procs)
        leftovers = self.scan_leftovers(exclude_pids=tracked)
        self.assertEqual(leftovers, [],
                         "descendants survived the absolute expiry: %r"
                         % leftovers)
        alive = [p for p in bystanders if p.poll() is None]
        self.assertEqual(len(alive), 2,
                         "bystanders must survive (got %d/2)" % len(alive))
        self.archive("abs-expiry", {
            "report": report,
            "entry_wall_seconds": round(elapsed, 2),
            "posts": len(posts),
            "window": {"approved_start": now,
                       "approved_deadline": now + 12.0},
        })
        print("  abs-expiry: outcome=time_limited_stop effective=%.2fs "
              "escalation=%s posts=%d leftovers=0 bystanders=2"
              % (report["effective_runtime_seconds"],
                 report["escalation"], len(posts)))

    @case
    def test_05_restart_cannot_extend_window(self):
        """First session runs to the clamped stop; state file byte-unchanged;
        a restart (fresh process, same state) is refused expired -- the
        window never renews."""
        info = self.host_provision(model_budget=4)
        sid = info["sid"]
        _, mport, mlog = self.start_slow_model()
        _, pport, _ = self.start_proxy(mport, info["model_budget_db"])
        codex_home = self.write_codex_home("restart", pport, sid)
        now = time.time()
        state = self.write_window_state("win-restart.json", now, now + 8.0)
        state_before = sha256_hex(state.read_bytes())

        entry1, _, _ = self.run_entry(state, codex_home, runtime=600.0)
        self.assertEqual(entry1.returncode, 3)
        rep1 = json.loads(entry1.stdout.strip().splitlines()[-1])
        self.assertEqual(rep1["outcome"], "time_limited_stop")
        self.assertTrue(rep1["runtime_clamped"])
        self.assertLessEqual(rep1["runtime_seconds"], 9.0)

        # The entry must not have written the window state (read-only).
        self.assertEqual(sha256_hex(state.read_bytes()), state_before,
                         "entry must never write the window state file")

        # RESTART: fresh entry process, same state file. now > deadline.
        entry2, _, _ = self.run_entry(state, codex_home, runtime=600.0)
        rep2_raw = entry2.stdout.strip().splitlines()[-1]
        rep2 = json.loads(rep2_raw)
        if entry2.returncode == 2:
            self.assertEqual(rep2["outcome"], "refused")
            self.assertEqual(rep2["refusal_reason"], "expired")
            restart_verdict = "refused_expired"
        else:
            # admitted only with the strictly shrunken remainder
            self.assertLess(rep2["effective_runtime_seconds"], 1.0,
                            "restart must not renew the window")
            restart_verdict = "admitted_shrunken_remainder"
        # state still unchanged after the restart attempt
        self.assertEqual(sha256_hex(state.read_bytes()), state_before)
        self.archive("restart", {
            "state_sha256_before": state_before,
            "state_sha256_after_restart": sha256_hex(state.read_bytes()),
            "first_report": rep1,
            "restart_report": rep2,
            "restart_verdict": restart_verdict,
        })
        print("  restart: first clamped stop %.2fs; restart verdict=%s; "
              "state sha unchanged" % (rep1["runtime_seconds"],
                                       restart_verdict))


def reclaim_report() -> dict:
    """Subprocess reclaim evidence for THIS harness's scope only."""
    out = subprocess.run(["ps", "aux"], capture_output=True, text=True).stdout
    scope = "worktrees/APO-107-apo-107"
    leftover = [l for l in out.splitlines()
                if scope in l
                and ("fake_model_server.py" in l or "model_quota_proxy.py"
                      in l or "codex_skillview_mcp.py" in l
                      or "renewal_entry.py" in l or "slow_model_server.py"
                      in l or "launch_entry.py" in l
                      or "window_launch_entry.py" in l)]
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
    print("---- APO-271 R12 summary ----")
    print("baseline: %s  prev_delivery: %s" % (BASELINE_COMMIT,
                                               PREV_DELIVERY_COMMIT))
    print("directive: %s  pi_gap: %s" % (DIRECTIVE_COMMENT_ID,
                                         PI_GAP_COMMENT_ID))
    print("cases: %d  pass: %d  fail: %d  errors: 0"
          % (total, passed, failures))
    print("codex_version: %s" % codex_version())
    print("subprocess_reclaim: leftover_children=%d"
          % reclaim["leftover_children"])
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
