import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CHECK = Path(__file__).resolve().parents[1] / "check.py"
sys.path.insert(0, str(CHECK.parent))
import check as admission  # noqa: E402


def run_cli(args, check=CHECK, timeout=None):
    completed = subprocess.run(
        [sys.executable, str(check), *args],
        check=False,
        capture_output=True,
        timeout=timeout,
    )
    return completed.returncode, completed.stdout, completed.stderr


def git_head(root):
    completed = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def init_repo(root):
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "test"], cwd=root, check=True, capture_output=True)
    write(root / "README.md", "fixture\n")
    subprocess.run(["git", "add", "README.md"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)
    return git_head(root)


def commit_all(root, message="fixture"):
    subprocess.run(["git", "add", "-A"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", message], cwd=root, check=True, capture_output=True)
    return git_head(root)


class AdmissionInventoryTest(unittest.TestCase):
    def test_version_fingerprint(self):
        code, out, err = run_cli(["--version"])
        digest = hashlib.sha256(CHECK.read_bytes()).hexdigest()
        self.assertEqual(code, 0)
        self.assertEqual(out.decode(), f"v1 {digest}\n")
        self.assertEqual(err, b"")

    def test_version_refuses_symlink_and_fifo(self):
        source = CHECK.read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            real = root / "real.py"
            real.write_bytes(source)
            link = root / "check.py"
            link.symlink_to(real)
            linked = subprocess.run(
                [sys.executable, str(link), "--version"],
                capture_output=True, timeout=3,
            )
            self.assertEqual(linked.returncode, 5)
            self.assertEqual(linked.stdout, b"")
            self.assertIn(b"regular file", linked.stderr)
            self.assertNotIn(b"Traceback", linked.stderr)
            self.assertEqual(real.read_bytes(), source)

            copied = root / "copy.py"
            copied.write_bytes(source)
            script = (
                "import importlib.util, os, sys\n"
                "from pathlib import Path\n"
                "path = Path(sys.argv[1])\n"
                "spec = importlib.util.spec_from_file_location('admission', path)\n"
                "mod = importlib.util.module_from_spec(spec)\n"
                "spec.loader.exec_module(mod)\n"
                "os.remove(path)\n"
                "os.mkfifo(path)\n"
                "holder = os.open(path, os.O_RDWR | os.O_NONBLOCK)\n"
                "try:\n"
                "    raise SystemExit(mod.main(['--version']))\n"
                "finally:\n"
                "    os.close(holder)\n"
            )
            fifo = subprocess.run(
                [sys.executable, "-c", script, str(copied)],
                capture_output=True, timeout=3,
            )
            self.assertEqual(fifo.returncode, 5)
            self.assertEqual(fifo.stdout, b"")
            self.assertIn(b"regular file", fifo.stderr)
            self.assertNotIn(b"Traceback", fifo.stderr)

    def test_current_repo_is_not_admitted(self):
        # S2-01 BLOCKED is bound to the current checklist wording
        # 「S1-01～08 仍未闭合」and 「限域通过」. watch/README.md allows a
        # full-page refresh; a wording change can move S2-01 to NOT_TESTED
        # while the run still exits 1 and s2_admitted stays false.
        head = git_head(ROOT)
        code, out = admission.assess(ROOT, head)
        parsed = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual(parsed["result"], "NOT_ADMITTED")
        self.assertIs(parsed["s2_admitted"], False)
        self.assertIsNone(parsed["evidence_stage"])
        self.assertIsNone(parsed["effective_stage"])
        self.assertEqual(parsed["head_sha"], head)
        self.assertIsInstance(parsed["worktree_dirty"], bool)
        if parsed["worktree_dirty"]:
            self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
        self.assertEqual(parsed["gates"]["S2-01"]["status"], "BLOCKED")
        self.assertIn("s1_gates_still_open", parsed["gates"]["S2-01"]["reasons"])
        self.assertIn("s1_limited_pass_is_not_baseline", parsed["gates"]["S2-01"]["reasons"])
        self.assertEqual(parsed["gates"]["S2-02"]["status"], "BLOCKED")
        maps = parsed["gates"]["S2-02"]["evidence"]["maps"]
        self.assertGreaterEqual(len(maps), 15)
        for item in maps:
            self.assertEqual(item["exit_code"], 1, item["path"])
            self.assertIn("coverage_missing", item["findings"], item["path"])
            self.assertIn("stale_map_sha", item["findings"], item["path"])
            self.assertIn("verifier_not_independent", item["findings"], item["path"])
            self.assertNotIn("missing_author", item["findings"], item["path"])
            self.assertNotIn("empty_steps", item["findings"], item["path"])
            self.assertNotIn("missing_measured_source", item["findings"], item["path"])
            raw = (ROOT / item["path"]).read_bytes()
            mapped = json.loads(raw)
            self.assertEqual(
                mapped["independent_verification"],
                {"status": "NOT_TESTED", "verifier": None, "head_sha": None},
                item["path"],
            )
        self.assertEqual(parsed["gates"]["S2-05"]["evidence"]["streak"], 0)
        self.assertNotEqual(parsed["gates"]["S2-07"]["status"], "PASS")
        for gate_id, body in parsed["gates"].items():
            self.assertNotEqual(body["status"], "PASS", gate_id)
            self.assertNotEqual(body["status"], "EVIDENCE_PRESENT", gate_id)

    def test_cli_current_repo_exit_1(self):
        head = git_head(ROOT)
        code, out, err = run_cli(["--root", str(ROOT), "--head-sha", head])
        parsed = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual(parsed["result"], "NOT_ADMITTED")
        self.assertEqual(err, b"")

    def test_symlink_root_is_input_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "repo"
            root.mkdir()
            head = init_repo(root)
            link = base / "root-link"
            link.symlink_to(root, target_is_directory=True)
            raw = str(link)
            for written in (raw, raw + "/", raw + "/.", raw + "/./"):
                code, out, err = run_cli(["--root", written, "--head-sha", head])
                parsed = json.loads(out)
                self.assertEqual(code, 5, written)
                self.assertEqual(parsed["result"], "INPUT_ERROR")
                self.assertEqual(parsed["reason"], "refusing symlink root")
                self.assertIs(parsed["s2_admitted"], False)
                self.assertIsNone(parsed["evidence_stage"])
                self.assertIsNone(parsed["effective_stage"])
                self.assertEqual(err, b"")
                self.assertNotIn(b"Traceback", err)
            for written in (str(root), str(root) + "/", str(root) + "/."):
                code, out, err = run_cli(["--root", written, "--head-sha", head])
                parsed = json.loads(out)
                self.assertEqual(code, 1, written)
                self.assertEqual(parsed["result"], "NOT_ADMITTED")
                self.assertEqual(parsed["head_sha"], head)
                self.assertIs(parsed["s2_admitted"], False)
                self.assertEqual(err, b"")

    def test_root_edge_cases_follow_last_component(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "repo"
            root.mkdir()
            (root / "sub").mkdir()
            head = init_repo(root)

            dangling = base / "dangling"
            dangling.symlink_to(base / "missing")
            code, out, err = run_cli(["--root", str(dangling), "--head-sha", head])
            parsed = json.loads(out)
            self.assertEqual(code, 5)
            self.assertEqual(parsed["reason"], "refusing symlink root")
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(err, b"")

            target = base / "afile"
            target.write_text("x\n", encoding="utf-8")
            filelink = base / "filelink"
            filelink.symlink_to(target)
            code, out, err = run_cli(["--root", str(filelink), "--head-sha", head])
            parsed = json.loads(out)
            self.assertEqual(code, 5)
            self.assertEqual(parsed["reason"], "refusing symlink root")
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(err, b"")

            real = base / "real"
            real.mkdir()
            nested = real / "repo"
            nested.mkdir()
            nested_head = init_repo(nested)
            ancestor = base / "anc"
            ancestor.symlink_to(real, target_is_directory=True)
            code, out, err = run_cli(["--root", str(ancestor / "repo"), "--head-sha", nested_head])
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertEqual(parsed["head_sha"], nested_head)
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(err, b"")

            to_sub = base / "to-sub"
            to_sub.symlink_to(root / "sub", target_is_directory=True)
            code, out, err = run_cli(["--root", str(to_sub), "--head-sha", head])
            parsed = json.loads(out)
            self.assertEqual(code, 5)
            self.assertEqual(parsed["reason"], "refusing symlink root")
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(err, b"")

            code, out, err = run_cli(["--root", str(to_sub) + "/..", "--head-sha", head])
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertEqual(parsed["head_sha"], head)
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(err, b"")

    def test_stale_head_is_finding(self):
        code, out = admission.assess(ROOT, "0" * 40)
        parsed = json.loads(out)
        self.assertEqual(code, 1)
        self.assertTrue(any(item["finding"] == "stale_head_sha" for item in parsed["findings"]))
        self.assertIs(parsed["s2_admitted"], False)

    def test_bad_head_is_input_error(self):
        code, out = admission.assess(ROOT, "not-a-sha")
        parsed = json.loads(out)
        self.assertEqual(code, 5)
        self.assertEqual(parsed["result"], "INPUT_ERROR")
        self.assertIs(parsed["s2_admitted"], False)

    def test_symlink_checklist_is_not_followed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "repo"
            root.mkdir()
            init_repo(root)
            outside = base / "outside-checklist.md"
            outside.write_text("outside bytes, no open-gate sentence\n", encoding="utf-8")
            checklist = root / "watch" / "s1-ruling-checklist.md"
            checklist.parent.mkdir(parents=True, exist_ok=True)
            checklist.symlink_to(outside)
            head = commit_all(root)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(parsed["gates"]["S2-01"]["status"], "BLOCKED")
            self.assertIn("s1_checklist_absent", parsed["gates"]["S2-01"]["reasons"])
            self.assertIn("s1_report_original_absent", parsed["gates"]["S2-01"]["reasons"])
            self.assertNotIn(
                hashlib.sha256(outside.read_bytes()).hexdigest(),
                out.decode(),
            )
            self.assertEqual(outside.read_text(encoding="utf-8"), "outside bytes, no open-gate sentence\n")

    def test_symlink_watch_directory_is_not_followed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "repo"
            root.mkdir()
            init_repo(root)
            outside = base / "outside-watch"
            outside.mkdir()
            (outside / "s1-ruling-checklist.md").write_text(
                "outside bytes, no open-gate sentence\n", encoding="utf-8"
            )
            (root / "watch").symlink_to(outside, target_is_directory=True)
            head = commit_all(root)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["gates"]["S2-01"]["status"], "BLOCKED")
            self.assertIn("s1_checklist_absent", parsed["gates"]["S2-01"]["reasons"])
            self.assertNotIn("outside bytes, no open-gate sentence", out.decode())
            self.assertIs(parsed["s2_admitted"], False)

    def test_fifo_public_files_do_not_hang(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "watch" / "s1-ruling-checklist.md", "S1-01～08 仍未闭合。\n")
            mapped = root / "capabilities" / "demo" / "feature-map.json"
            write(mapped, "{}\n")
            head = commit_all(root)
            mapped.unlink()
            os.mkfifo(mapped)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            maps = parsed["gates"]["S2-02"]["evidence"]["maps"]
            self.assertEqual(code, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertEqual(maps[0]["path"], "capabilities/demo/feature-map.json")
            self.assertEqual(maps[0]["exit_code"], 5)
            self.assertIn("map_unreadable", maps[0]["findings"])
            self.assertEqual(parsed["gates"]["S2-02"]["status"], "BLOCKED")
            self.assertIs(parsed["s2_admitted"], False)

    def test_non_utf8_checklist_keeps_full_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            checklist = root / "watch" / "s1-ruling-checklist.md"
            checklist.parent.mkdir(parents=True, exist_ok=True)
            checklist.write_bytes(b"\xff\xfe not utf8\n")
            head = commit_all(root)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertEqual(set(parsed["gates"]), set(admission.GATES))
            self.assertEqual(parsed["gates"]["S2-01"]["status"], "BLOCKED")
            self.assertIn("s1_checklist_unreadable", parsed["gates"]["S2-01"]["reasons"])
            self.assertIn("s1_report_original_absent", parsed["gates"]["S2-01"]["reasons"])
            self.assertEqual(parsed["gates"]["S2-01"]["evidence"]["s1_report_candidates_present"], [])
            self.assertEqual(
                parsed["gates"]["S2-01"]["evidence"]["s1_checklist_sha256"],
                hashlib.sha256(b"\xff\xfe not utf8\n").hexdigest(),
            )
            self.assertIs(parsed["s2_admitted"], False)
            self.assertNotIn("codec", out.decode())
            cli_code, cli_out, cli_err = run_cli(["--root", str(root), "--head-sha", head])
            cli = json.loads(cli_out)
            self.assertEqual(cli_code, 1)
            self.assertEqual(cli["gates"]["S2-01"]["status"], "BLOCKED")
            self.assertIn("s1_report_original_absent", cli["gates"]["S2-01"]["reasons"])
            self.assertEqual(cli_err, b"")

    def test_empty_or_oversized_checklist_keeps_full_report(self):
        cases = (b"", b"x" * (1024 * 1024 + 1))
        for raw in cases:
            with self.subTest(size=len(raw)):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    init_repo(root)
                    checklist = root / "watch" / "s1-ruling-checklist.md"
                    checklist.parent.mkdir(parents=True, exist_ok=True)
                    checklist.write_bytes(raw)
                    head = commit_all(root)
                    code, out = admission.assess(root, head)
                    parsed = json.loads(out)
                    self.assertEqual(code, 1)
                    self.assertEqual(parsed["result"], "NOT_ADMITTED")
                    self.assertEqual(set(parsed["gates"]), set(admission.GATES))
                    self.assertEqual(parsed["gates"]["S2-01"]["status"], "BLOCKED")
                    self.assertIn("s1_checklist_unreadable", parsed["gates"]["S2-01"]["reasons"])
                    self.assertIn("frozen_zip_rerun_not_tested", parsed["gates"]["S2-01"]["reasons"])
                    self.assertEqual(parsed["gates"]["S2-01"]["evidence"]["frozen_zip_candidates_present"], [])
                    self.assertIs(parsed["s2_admitted"], False)
                    self.assertNotIn("expected bounded", out.decode())

    def test_readme_exit_table_keeps_unreadable_public_files_on_exit_one(self):
        readme = (CHECK.parent / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("清单、检测器等盘点所读公开文件无法按 1MiB 上限读取", readme)
        self.assertIn("清单为空、超过 1MiB、无法按上限读取或不是 UTF-8 时，记入 S2-01 并保留整份报告", readme)
        self.assertIn("`--root` 里的 `history.py` 或 `loop_closure/README.md` 为空、超过 1MiB 或无法按上限读取时，记入 S2-03 并保留整份报告", readme)
        self.assertIn("同树 `detect.py` 缺失、为空、超过 1MiB、无法读取或导入失败", readme)
        self.assertNotIn("`detect.py`、`history.py` 或 `loop_closure/README.md` 为空、超过 1MiB 或无法按上限读取时，记入 S2-03 并保留整份报告，进程退出 1", readme)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            checklist = root / "watch" / "s1-ruling-checklist.md"
            checklist.parent.mkdir(parents=True, exist_ok=True)
            checklist.write_bytes(b"")
            head = commit_all(root)
            code, out, err = run_cli(["--root", str(root), "--head-sha", head])
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertEqual(set(parsed["gates"]), set(admission.GATES))
            self.assertEqual(parsed["gates"]["S2-01"]["status"], "BLOCKED")
            self.assertIn("s1_checklist_unreadable", parsed["gates"]["S2-01"]["reasons"])
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(err, b"")

    def test_same_tree_empty_detect_exits_five(self):
        loop = CHECK.parents[1] / "loop_closure"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            dest_check = root / "capabilities" / "s2_admission" / "check.py"
            dest_loop = root / "capabilities" / "loop_closure"
            dest_check.parent.mkdir(parents=True, exist_ok=True)
            dest_loop.mkdir(parents=True, exist_ok=True)
            shutil.copy2(CHECK, dest_check)
            shutil.copy2(loop / "map_coverage.py", dest_loop / "map_coverage.py")
            shutil.copy2(loop / "detect.py", dest_loop / "detect.py")
            write(root / "control" / "loop_status" / "history.py", "# history\n")
            (dest_loop / "detect.py").write_bytes(b"")
            head = commit_all(root)
            code, out, err = run_cli(
                ["--root", str(root), "--head-sha", head],
                check=dest_check,
            )
            parsed = json.loads(out)
            self.assertEqual(code, 5)
            self.assertEqual(parsed["result"], "INPUT_ERROR")
            self.assertNotIn("gates", parsed)
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(err, b"")
            self.assertNotIn(b"Traceback", err)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "capabilities" / "loop_closure" / "detect.py", "")
            write(root / "control" / "loop_status" / "history.py", "# history\n")
            head = commit_all(root)
            code, out, err = run_cli(["--root", str(root), "--head-sha", head])
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertEqual(set(parsed["gates"]), set(admission.GATES))
            self.assertEqual(parsed["gates"]["S2-03"]["status"], "BLOCKED")
            self.assertIn("detector_component_unreadable", parsed["gates"]["S2-03"]["reasons"])
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(err, b"")

    def test_non_utf8_loop_readme_keeps_full_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "watch" / "s1-ruling-checklist.md", "S1-01～08 仍未闭合。\n")
            write(root / "capabilities" / "loop_closure" / "detect.py", "# detect\n")
            write(root / "control" / "loop_status" / "history.py", "# history\n")
            readme = root / "capabilities" / "loop_closure" / "README.md"
            readme.write_bytes(b"\xff\xfe")
            head = commit_all(root)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertEqual(set(parsed["gates"]), set(admission.GATES))
            self.assertEqual(parsed["gates"]["S2-03"]["status"], "NOT_TESTED")
            self.assertIn("loop_closure_readme_not_utf8", parsed["gates"]["S2-03"]["reasons"])
            self.assertNotIn("loop_closure_records_ls6_unimplemented", parsed["gates"]["S2-03"]["reasons"])
            self.assertEqual(
                parsed["gates"]["S2-03"]["evidence"]["loop_closure_readme_sha256"],
                hashlib.sha256(b"\xff\xfe").hexdigest(),
            )
            self.assertIs(parsed["s2_admitted"], False)
            self.assertNotIn("codec", out.decode())

    def test_unreadable_s2_03_files_keep_full_report(self):
        cases = (
            ("detect", "capabilities/loop_closure/detect.py", b"", "BLOCKED", "detector_component_unreadable"),
            ("detect-big", "capabilities/loop_closure/detect.py", b"x" * (1024 * 1024 + 1), "BLOCKED", "detector_component_unreadable"),
            ("history", "control/loop_status/history.py", b"", "BLOCKED", "detector_component_unreadable"),
            ("readme", "capabilities/loop_closure/README.md", b"", "NOT_TESTED", "loop_closure_readme_unreadable"),
            ("readme-big", "capabilities/loop_closure/README.md", b"x" * (1024 * 1024 + 1), "NOT_TESTED", "loop_closure_readme_unreadable"),
        )
        for label, rel, raw, status, reason in cases:
            with self.subTest(label=label):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    init_repo(root)
                    write(root / "watch" / "s1-ruling-checklist.md", "S1-01～08 仍未闭合。\n")
                    write(root / "capabilities" / "loop_closure" / "detect.py", "# detect\n")
                    write(root / "control" / "loop_status" / "history.py", "# history\n")
                    write(root / "capabilities" / "loop_closure" / "README.md", "LS-6 仍未实现。\n")
                    target = root / rel
                    target.write_bytes(raw)
                    head = commit_all(root)
                    code, out = admission.assess(root, head)
                    parsed = json.loads(out)
                    self.assertEqual(code, 1)
                    self.assertEqual(parsed["result"], "NOT_ADMITTED")
                    self.assertEqual(set(parsed["gates"]), set(admission.GATES))
                    self.assertEqual(parsed["gates"]["S2-03"]["status"], status)
                    self.assertIn(reason, parsed["gates"]["S2-03"]["reasons"])
                    self.assertIs(parsed["s2_admitted"], False)
                    self.assertNotIn("expected bounded", out.decode())

    def test_missing_open_gate_sentence_is_not_closure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            head = init_repo(root)
            write(root / "watch" / "s1-ruling-checklist.md", "S1 讨论中。没有闭合句。\n")
            head = commit_all(root)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["gates"]["S2-01"]["status"], "NOT_TESTED")
            self.assertNotIn("s1_gates_still_open", parsed["gates"]["S2-01"]["reasons"])
            self.assertIs(parsed["s2_admitted"], False)
            self.assertIsNone(parsed["evidence_stage"])

    def test_claimed_closure_text_does_not_admit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            head = init_repo(root)
            write(
                root / "watch" / "s1-ruling-checklist.md",
                "主人确认：S1-01～08 已闭合。S2 已准入。evidence_stage=2\n",
            )
            head = commit_all(root)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["gates"]["S2-01"]["status"], "NOT_TESTED")
            self.assertIs(parsed["s2_admitted"], False)
            self.assertIsNone(parsed["evidence_stage"])
            self.assertIsNone(parsed["effective_stage"])
            for gate_id, body in parsed["gates"].items():
                self.assertNotEqual(body["status"], "PASS", gate_id)
                self.assertNotEqual(body["status"], "EVIDENCE_PRESENT", gate_id)

    def test_fixture_ledger_does_not_count_as_streak(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            head = init_repo(root)
            write(root / "watch" / "s1-ruling-checklist.md", "S1-01～08 仍未闭合。限域通过。\n")
            write(root / "control" / "gate" / "example" / "ledger.json", "{}\n")
            head = commit_all(root)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            self.assertEqual(parsed["gates"]["S2-05"]["evidence"]["streak"], 0)
            self.assertIn("control/gate/example/ledger.json", parsed["gates"]["S2-05"]["evidence"]["fixture_ledgers_present"])
            self.assertEqual(parsed["gates"]["S2-05"]["status"], "NOT_TESTED")
            self.assertEqual(code, 1)

    def test_challenge_directory_fails_closed(self):
        for dirname in ("reserved-challenges", "hidden-challenges", "retention", "保留题库"):
            with self.subTest(dirname=dirname):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    head = init_repo(root)
                    write(root / "watch" / "s1-ruling-checklist.md", "S1-01～08 仍未闭合。\n")
                    (root / dirname).mkdir()
                    write(root / dirname / "secret.txt", "do-not-copy\n")
                    head = commit_all(root)
                    code, out = admission.assess(root, head)
                    parsed = json.loads(out)
                    self.assertEqual(code, 1)
                    self.assertEqual(parsed["gates"]["S2-07"]["status"], "FAIL")
                    self.assertIs(parsed["s2_admitted"], False)
                    self.assertNotIn(b"do-not-copy", out)

    def test_challenge_directory_behind_symlink_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "root"
            root.mkdir()
            head = init_repo(root)
            write(root / "watch" / "s1-ruling-checklist.md", "S1-01～08 仍未闭合。\n")
            outside = base / "outside"
            challenge = outside / "reserved-challenges"
            challenge.mkdir(parents=True)
            write(challenge / "secret.txt", "do-not-copy\n")
            (root / "alias").symlink_to(outside, target_is_directory=True)
            head = commit_all(root)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["gates"]["S2-07"]["status"], "FAIL")
            self.assertIn("alias/reserved-challenges", parsed["gates"]["S2-07"]["evidence"]["paths"])
            self.assertIs(parsed["s2_admitted"], False)
            self.assertNotIn(b"do-not-copy", out)

    def test_symlink_to_reserved_directory_itself_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "root"
            root.mkdir()
            head = init_repo(root)
            write(root / "watch" / "s1-ruling-checklist.md", "S1-01～08 仍未闭合。\n")
            challenge = base / "reserved-challenges"
            challenge.mkdir()
            write(challenge / "secret.txt", "do-not-copy\n")
            (root / "alias").symlink_to(challenge, target_is_directory=True)
            nested = root / "nested"
            nested.mkdir()
            (nested / "link").symlink_to(challenge, target_is_directory=True)
            head = commit_all(root)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            paths = parsed["gates"]["S2-07"]["evidence"]["paths"]
            self.assertEqual(code, 1)
            self.assertEqual(parsed["gates"]["S2-07"]["status"], "FAIL")
            self.assertIn("alias", paths)
            self.assertIn("nested/link", paths)
            self.assertIs(parsed["s2_admitted"], False)
            self.assertNotIn(b"do-not-copy", out)

    def test_challenge_scan_budget_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "root"
            root.mkdir()
            head = init_repo(root)
            write(root / "watch" / "s1-ruling-checklist.md", "S1-01～08 仍未闭合。\n")
            outside = base / "outside"
            outside.mkdir()
            for index in range(admission.MAX_CHALLENGE_SCAN_DIRS + 1):
                (outside / ("d%d" % index)).mkdir()
            (root / "alias").symlink_to(outside, target_is_directory=True)
            head = commit_all(root)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["gates"]["S2-07"]["status"], "FAIL")
            self.assertIn("challenge_scan_incomplete", parsed["gates"]["S2-07"]["reasons"])
            self.assertIs(parsed["s2_admitted"], False)

    def test_challenge_scan_entry_budget_stops_before_full_listing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            huge = root / "huge"
            huge.mkdir(parents=True)
            for index in range(40):
                write(huge / ("f%d" % index), "x\n")
            consumed = {"n": 0}
            real_scandir = admission.os.scandir

            class Counting:
                def __init__(self, iterator, path):
                    self.iterator = iterator
                    self.path = os.fspath(path)

                def __iter__(self):
                    return self

                def __next__(self):
                    entry = next(self.iterator)
                    if self.path == os.fspath(huge):
                        consumed["n"] += 1
                    return entry

                def close(self):
                    closer = getattr(self.iterator, "close", None)
                    if closer:
                        closer()

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    self.close()

            def wrapped(path):
                return Counting(real_scandir(path), path)

            old_budget = admission.MAX_CHALLENGE_SCAN_ENTRIES
            admission.MAX_CHALLENGE_SCAN_ENTRIES = 8
            admission.os.scandir = wrapped
            try:
                result = admission.inventory_s2_07(root)
            finally:
                admission.MAX_CHALLENGE_SCAN_ENTRIES = old_budget
                admission.os.scandir = real_scandir
            self.assertEqual(result["status"], "FAIL")
            self.assertIn("challenge_scan_incomplete", result["reasons"])
            # root 先消耗 1 项（huge），剩余预算内只再读 huge 的前若干项。
            self.assertEqual(consumed["n"], 8)
            self.assertLess(consumed["n"], 40)

    def test_unreadable_directory_fails_challenge_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            head = init_repo(root)
            write(root / "watch" / "s1-ruling-checklist.md", "S1-01～08 仍未闭合。\n")
            blocked = root / "blocked"
            blocked.mkdir()
            head = commit_all(root)
            real_scandir = admission.os.scandir

            def wrapped(path):
                target = os.fspath(path)
                if target == os.fspath(blocked) or os.path.realpath(target) == os.path.realpath(blocked):
                    raise PermissionError("blocked")
                return real_scandir(path)

            admission.os.scandir = wrapped
            try:
                result = admission.inventory_s2_07(root)
            finally:
                admission.os.scandir = real_scandir
            self.assertEqual(result["status"], "FAIL")
            self.assertIn("challenge_scan_incomplete", result["reasons"])
            self.assertIn("blocked", result["evidence"]["unreadable"])

    def test_s2_02_reads_feature_maps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            head = init_repo(root)
            write(root / "watch" / "s1-ruling-checklist.md", "S1-01～08 仍未闭合。\n")
            head = commit_all(root)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            self.assertEqual(parsed["gates"]["S2-02"]["status"], "BLOCKED")
            self.assertIn("no_capability_maps", parsed["gates"]["S2-02"]["reasons"])
            write(
                root / "capabilities" / "demo" / "feature-map.json",
                json.dumps({
                    "producer": "fixture",
                    "steps": [{
                        "id": "one",
                        "command": "true",
                        "expected": "ok",
                        "measured_source": "fixture",
                    }],
                    "independent_verification": {
                        "status": "reproduced",
                        "verifier": "other",
                        "head_sha": "0" * 40,
                    },
                }) + "\n",
            )
            head = commit_all(root)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            maps = parsed["gates"]["S2-02"]["evidence"]["maps"]
            self.assertEqual(len(maps), 1)
            self.assertEqual(maps[0]["path"], "capabilities/demo/feature-map.json")
            self.assertEqual(maps[0]["exit_code"], 1)
            self.assertIn("coverage_missing", maps[0]["findings"])
            self.assertIn("stale_map_sha", maps[0]["findings"])
            self.assertEqual(parsed["gates"]["S2-02"]["status"], "BLOCKED")
            self.assertEqual(code, 1)

    def test_s2_01_checks_public_paths_without_admitting(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            head = init_repo(root)
            write(root / "watch" / "s1-ruling-checklist.md", "主人确认：S1-01～08 已闭合。\n")
            write(root / "watch" / "s1-report-original.md", "original report bytes\n")
            write(root / "watch" / "s1-frozen.zip", "not-a-real-zip\n")
            write(root / "watch" / "s1-closure-receipt.json", "{}\n")
            head = commit_all(root)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            reasons = parsed["gates"]["S2-01"]["reasons"]
            self.assertEqual(parsed["gates"]["S2-01"]["status"], "NOT_TESTED")
            self.assertIn("s1_report_present_but_not_authenticated_here", reasons)
            self.assertIn("frozen_zip_present_but_rerun_not_tested", reasons)
            self.assertIn("s1_closure_receipt_present_but_not_authenticated_here", reasons)
            self.assertNotIn("s1_report_original_absent", reasons)
            self.assertEqual(code, 1)
            self.assertIs(parsed["s2_admitted"], False)

    def test_output_is_deterministic_and_read_only(self):
        head = git_head(ROOT)
        before = {path: path.read_bytes() for path in ROOT.rglob("watch/s1-ruling-checklist.md")}
        code1, out1 = admission.assess(ROOT, head)
        code2, out2 = admission.assess(ROOT, head)
        self.assertEqual((code1, out1), (code2, out2))
        after = {path: path.read_bytes() for path in ROOT.rglob("watch/s1-ruling-checklist.md")}
        self.assertEqual(before, after)

    def test_usage_error_exit_2(self):
        code, out, err = run_cli([])
        self.assertEqual(code, 2)
        self.assertEqual(out, b"")
        self.assertTrue(err)

    def test_missing_s1_checklist_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            head = init_repo(root)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["gates"]["S2-01"]["status"], "BLOCKED")
            self.assertIn("s1_checklist_absent", parsed["gates"]["S2-01"]["reasons"])
            self.assertIn("s1_closure_receipt_absent", parsed["gates"]["S2-01"]["reasons"])
            self.assertEqual(parsed["gates"]["S2-01"]["evidence"]["s1_closure_receipt_candidates_present"], [])
            self.assertIs(parsed["s2_admitted"], False)

    def test_unreadable_checklist_still_checks_public_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            checklist = root / "watch" / "s1-ruling-checklist.md"
            checklist.parent.mkdir(parents=True, exist_ok=True)
            checklist.write_bytes(b"\xff\xfe\n")
            write(root / "watch" / "s1-report-original.md", "original report bytes\n")
            head = commit_all(root)
            code, out, err = run_cli(["--root", str(root), "--head-sha", head])
            parsed = json.loads(out)
            reasons = parsed["gates"]["S2-01"]["reasons"]
            evidence = parsed["gates"]["S2-01"]["evidence"]
            self.assertEqual(code, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertEqual(parsed["gates"]["S2-01"]["status"], "BLOCKED")
            self.assertIn("s1_checklist_unreadable", reasons)
            self.assertIn("s1_report_present_but_not_authenticated_here", reasons)
            self.assertEqual(evidence["s1_report_candidates_present"], ["watch/s1-report-original.md"])
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(err, b"")

    def test_dirty_worktree_is_finding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "watch" / "s1-ruling-checklist.md", "S1-01～08 仍未闭合。限域通过。\n")
            head = commit_all(root)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertEqual(parsed["gates"]["S2-01"]["status"], "BLOCKED")
            write(root / "watch" / "s1-ruling-checklist.md", "S1-01～08 已闭合。\n")
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertIs(parsed["worktree_dirty"], True)
            self.assertEqual(parsed["head_sha"], head)
            self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(parsed["gates"]["S2-01"]["status"], "NOT_TESTED")
            self.assertIs(parsed["s2_admitted"], False)
            self.assertIsNone(parsed["evidence_stage"])

    def test_deep_map_keeps_full_report(self):
        def measured_depth(value, depth=1):
            if isinstance(value, dict):
                return max([depth] + [measured_depth(child, depth + 1) for child in value.values()])
            if isinstance(value, list):
                return max([depth] + [measured_depth(child, depth + 1) for child in value])
            return depth

        def map_with_depth(target):
            payload = {
                "producer": "fixture",
                "steps": [{
                    "id": "one",
                    "command": "true",
                    "expected": "ok",
                    "measured_source": "fixture",
                }],
                "independent_verification": {
                    "status": "NOT_TESTED",
                    "verifier": None,
                    "head_sha": None,
                },
            }
            current = payload
            while measured_depth(payload) < target:
                nxt = {"k": None}
                current["extra"] = nxt
                current = nxt
            self.assertEqual(measured_depth(payload), target)
            return payload

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "watch" / "s1-ruling-checklist.md", "S1-01～08 仍未闭合。\n")
            path = root / "capabilities" / "demo" / "feature-map.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            write(path, json.dumps(map_with_depth(64)) + "\n")
            head = commit_all(root)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            maps = parsed["gates"]["S2-02"]["evidence"]["maps"]
            self.assertEqual(code, 1)
            self.assertEqual(maps[0]["exit_code"], 1)
            self.assertIn("coverage_missing", maps[0]["findings"])
            self.assertNotIn("map_unreadable", maps[0]["findings"])
            write(path, json.dumps(map_with_depth(65)) + "\n")
            head = commit_all(root)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertEqual(set(parsed["gates"]), set(admission.GATES))
            maps = parsed["gates"]["S2-02"]["evidence"]["maps"]
            self.assertEqual(len(maps), 1)
            self.assertEqual(maps[0]["path"], "capabilities/demo/feature-map.json")
            self.assertEqual(maps[0]["exit_code"], 5)
            self.assertIn("map_unreadable", maps[0]["findings"])
            self.assertEqual(parsed["gates"]["S2-02"]["status"], "BLOCKED")
            self.assertIs(parsed["s2_admitted"], False)

    def test_invalid_map_records_input_error(self):
        cases = (
            "{not json\n",
            "[1]\n",
            '{"author":"a","author":"b","steps":[]}\n',
        )
        for body in cases:
            with self.subTest(body=body):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    init_repo(root)
                    write(root / "watch" / "s1-ruling-checklist.md", "S1-01～08 仍未闭合。\n")
                    write(root / "capabilities" / "demo" / "feature-map.json", body)
                    head = commit_all(root)
                    code, out, err = run_cli(["--root", str(root), "--head-sha", head])
                    parsed = json.loads(out)
                    maps = parsed["gates"]["S2-02"]["evidence"]["maps"]
                    self.assertEqual(code, 1)
                    self.assertEqual(parsed["result"], "NOT_ADMITTED")
                    self.assertEqual(set(parsed["gates"]), set(admission.GATES))
                    self.assertEqual(len(maps), 1)
                    self.assertEqual(maps[0]["exit_code"], 5)
                    self.assertEqual(maps[0]["findings"], ["map_input_error"])
                    self.assertEqual(parsed["gates"]["S2-02"]["status"], "BLOCKED")
                    self.assertIs(parsed["s2_admitted"], False)
                    self.assertIsNone(parsed["evidence_stage"])
                    self.assertIsNone(parsed["effective_stage"])
                    self.assertEqual(err, b"")

    def test_oversized_map_keeps_full_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "watch" / "s1-ruling-checklist.md", "S1-01～08 仍未闭合。\n")
            path = root / "capabilities" / "demo" / "feature-map.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x" * (1024 * 1024 + 1))
            head = commit_all(root)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertIn("gates", parsed)
            self.assertEqual(set(parsed["gates"]), set(admission.GATES))
            maps = parsed["gates"]["S2-02"]["evidence"]["maps"]
            self.assertEqual(len(maps), 1)
            self.assertEqual(maps[0]["path"], "capabilities/demo/feature-map.json")
            self.assertEqual(maps[0]["exit_code"], 5)
            self.assertIn("map_unreadable", maps[0]["findings"])
            self.assertEqual(parsed["gates"]["S2-02"]["status"], "BLOCKED")
            self.assertIs(parsed["s2_admitted"], False)

    def test_hung_git_exits_five(self):
        real_git = shutil.which("git")
        self.assertIsNotNone(real_git)
        script = (
            "import importlib.util, sys\n"
            "spec = importlib.util.spec_from_file_location('admission', sys.argv[1])\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
            "mod.GIT_TIMEOUT_SECONDS = 3\n"
            "raise SystemExit(mod.main(sys.argv[2:]))\n"
        )
        cases = (
            ("#!/bin/sh\nsleep 30\nexit 0\n", "git rev-parse HEAD timed out"),
            (
                "#!/bin/sh\n"
                "for arg in \"$@\"; do\n"
                "  if [ \"$arg\" = status ]; then\n"
                "    sleep 30\n"
                "    exit 0\n"
                "  fi\n"
                "done\n"
                f"exec {real_git} \"$@\"\n",
                "git status timed out",
            ),
        )
        for body, reason in cases:
            with self.subTest(reason=reason):
                with tempfile.TemporaryDirectory() as tmp:
                    base = Path(tmp)
                    root = base / "repo"
                    root.mkdir()
                    head = init_repo(root)
                    bindir = base / "bin"
                    bindir.mkdir()
                    fake = bindir / "git"
                    fake.write_text(body, encoding="utf-8")
                    fake.chmod(0o755)
                    env = os.environ.copy()
                    env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
                    completed = subprocess.run(
                        [sys.executable, "-c", script, str(CHECK), "--root", str(root), "--head-sha", head],
                        capture_output=True,
                        timeout=8,
                        env=env,
                    )
                    parsed = json.loads(completed.stdout)
                    self.assertEqual(completed.returncode, 5)
                    self.assertEqual(parsed["result"], "INPUT_ERROR")
                    self.assertEqual(parsed["reason"], reason)
                    self.assertIs(parsed["s2_admitted"], False)
                    self.assertIsNone(parsed["evidence_stage"])
                    self.assertIsNone(parsed["effective_stage"])
                    self.assertEqual(completed.stderr, b"")
                    self.assertNotIn(b"Traceback", completed.stderr)

    def test_unlistable_capabilities_is_not_no_maps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            head = init_repo(root)
            write(root / "capabilities" / "demo" / "feature-map.json", "{}\n")
            head = commit_all(root)
            blocked = root / "capabilities"
            real_scandir = admission.os.scandir

            def wrapped(path):
                target = os.fspath(path)
                if target == os.fspath(blocked) or os.path.realpath(target) == os.path.realpath(blocked):
                    raise PermissionError("blocked")
                return real_scandir(path)

            admission.os.scandir = wrapped
            try:
                code, out = admission.assess(root, head)
            finally:
                admission.os.scandir = real_scandir
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertEqual(parsed["gates"]["S2-02"]["status"], "BLOCKED")
            self.assertEqual(parsed["gates"]["S2-02"]["reasons"], ["capability_maps_unreadable"])
            self.assertEqual(set(parsed["gates"]), set(admission.GATES))
            self.assertIs(parsed["s2_admitted"], False)
            cli_code, cli_out, cli_err = run_cli(["--root", str(root), "--head-sha", head])
            restored = json.loads(cli_out)
            self.assertEqual(cli_code, 1)
            self.assertNotEqual(restored["gates"]["S2-02"]["reasons"], ["capability_maps_unreadable"])
            self.assertNotEqual(restored["gates"]["S2-02"]["reasons"], ["no_capability_maps"])
            self.assertEqual(cli_err, b"")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "capabilities", "not a directory\n")
            head = commit_all(root)
            code, out, err = run_cli(["--root", str(root), "--head-sha", head])
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["gates"]["S2-02"]["reasons"], ["capability_maps_unreadable"])
            self.assertEqual(set(parsed["gates"]), set(admission.GATES))
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(err, b"")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            head = init_repo(root)
            code, out = admission.assess(root, head)
            parsed = json.loads(out)
            self.assertEqual(parsed["gates"]["S2-02"]["reasons"], ["no_capability_maps"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            real = root / "real-caps"
            write(real / "demo" / "feature-map.json", "{}\n")
            (root / "capabilities").symlink_to(real)
            head = commit_all(root)
            code, out, err = run_cli(["--root", str(root), "--head-sha", head])
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["gates"]["S2-02"]["reasons"], ["capability_maps_unreadable"])
            self.assertEqual(set(parsed["gates"]), set(admission.GATES))
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(err, b"")

    def test_unlistable_capability_child_is_not_no_maps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "capabilities" / "hidden" / "feature-map.json", "{}\n")
            head = commit_all(root)
            blocked = root / "capabilities" / "hidden"
            real_scandir = admission.os.scandir

            def wrapped(path):
                target = os.fspath(path)
                if target == os.fspath(blocked) or os.path.realpath(target) == os.path.realpath(blocked):
                    raise PermissionError("blocked")
                return real_scandir(path)

            admission.os.scandir = wrapped
            try:
                code, out = admission.assess(root, head)
            finally:
                admission.os.scandir = real_scandir
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertEqual(parsed["gates"]["S2-02"]["status"], "BLOCKED")
            self.assertEqual(parsed["gates"]["S2-02"]["reasons"], ["capability_maps_unreadable"])
            self.assertEqual(set(parsed["gates"]), set(admission.GATES))
            self.assertIs(parsed["s2_admitted"], False)
            cli_code, cli_out, cli_err = run_cli(["--root", str(root), "--head-sha", head])
            restored = json.loads(cli_out)
            self.assertEqual(cli_code, 1)
            self.assertNotEqual(restored["gates"]["S2-02"]["reasons"], ["capability_maps_unreadable"])
            self.assertNotEqual(restored["gates"]["S2-02"]["reasons"], ["no_capability_maps"])
            self.assertEqual(cli_err, b"")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "capabilities" / "demo" / "feature-map.json", "{}\n")
            write(root / "capabilities" / "hidden" / "feature-map.json", "{}\n")
            head = commit_all(root)
            blocked = root / "capabilities" / "hidden"
            real_scandir = admission.os.scandir

            def wrapped_mixed(path):
                target = os.fspath(path)
                if target == os.fspath(blocked) or os.path.realpath(target) == os.path.realpath(blocked):
                    raise PermissionError("blocked")
                return real_scandir(path)

            admission.os.scandir = wrapped_mixed
            try:
                code, out = admission.assess(root, head)
            finally:
                admission.os.scandir = real_scandir
            parsed = json.loads(out)
            self.assertEqual(code, 1)
            self.assertEqual(parsed["gates"]["S2-02"]["status"], "BLOCKED")
            self.assertIn("capability_maps_unreadable", parsed["gates"]["S2-02"]["reasons"])
            self.assertEqual(
                [item["path"] for item in parsed["gates"]["S2-02"]["evidence"]["maps"]],
                ["capabilities/demo/feature-map.json"],
            )
            self.assertEqual(set(parsed["gates"]), set(admission.GATES))
            self.assertIs(parsed["s2_admitted"], False)

    def test_git_dir_does_not_rebind_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "root"
            other = base / "other"
            root.mkdir()
            other.mkdir()
            head = init_repo(root)
            other_head = init_repo(other)
            write(other / "README.md", "other fixture\n")
            other_head = commit_all(other, "other")
            self.assertNotEqual(head, other_head)
            (other / "README.md").write_text("dirty other\n", encoding="utf-8")
            env = os.environ.copy()
            env["GIT_DIR"] = str(other / ".git")
            env["GIT_WORK_TREE"] = str(other)
            mismatched = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", other_head],
                capture_output=True,
                timeout=20,
                env=env,
            )
            parsed = json.loads(mismatched.stdout)
            self.assertEqual(mismatched.returncode, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertEqual(parsed["head_sha"], head)
            self.assertEqual(parsed["expected_head_sha"], other_head)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertTrue(any(item["finding"] == "stale_head_sha" for item in parsed["findings"]))
            self.assertIs(parsed["s2_admitted"], False)
            self.assertIsNone(parsed["evidence_stage"])
            self.assertIsNone(parsed["effective_stage"])
            self.assertEqual(set(parsed["gates"]), set(admission.GATES))
            matched = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
                env=env,
            )
            matched_parsed = json.loads(matched.stdout)
            self.assertEqual(matched.returncode, 1)
            self.assertEqual(matched_parsed["head_sha"], head)
            self.assertIs(matched_parsed["worktree_dirty"], False)
            self.assertFalse(any(item["finding"] == "stale_head_sha" for item in matched_parsed["findings"]))
            self.assertEqual(matched.stderr, b"")
            linked = base / "linked"
            subprocess.run(
                ["git", "-C", str(root), "worktree", "add", "--detach", str(linked)],
                check=True,
                capture_output=True,
            )
            linked_head = git_head(linked)
            linked_run = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(linked), "--head-sha", linked_head],
                capture_output=True,
                timeout=20,
            )
            linked_parsed = json.loads(linked_run.stdout)
            self.assertEqual(linked_run.returncode, 1)
            self.assertEqual(linked_parsed["head_sha"], linked_head)
            self.assertEqual(linked_parsed["result"], "NOT_ADMITTED")
            self.assertIs(linked_parsed["s2_admitted"], False)

    def test_git_config_does_not_hide_dirty_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "root"
            root.mkdir()
            head = init_repo(root)
            (root / "dirty.txt").write_text("dirty\n", encoding="utf-8")
            cases = []
            count_env = os.environ.copy()
            count_env["GIT_CONFIG_COUNT"] = "1"
            count_env["GIT_CONFIG_KEY_0"] = "status.showUntrackedFiles"
            count_env["GIT_CONFIG_VALUE_0"] = "no"
            cases.append(("count-untracked", count_env))
            outside = base / "outside"
            outside.mkdir()
            global_cfg = outside / "caller-global.gitconfig"
            global_cfg.write_text("[status]\n\tshowUntrackedFiles = no\n", encoding="utf-8")
            global_env = os.environ.copy()
            global_env["GIT_CONFIG_GLOBAL"] = str(global_cfg)
            cases.append(("global-untracked", global_env))
            exclude = outside / "caller-exclude"
            exclude.write_text("dirty.txt\n", encoding="utf-8")
            exclude_env = os.environ.copy()
            exclude_env["GIT_CONFIG_COUNT"] = "1"
            exclude_env["GIT_CONFIG_KEY_0"] = "core.excludesFile"
            exclude_env["GIT_CONFIG_VALUE_0"] = str(exclude)
            cases.append(("count-excludes", exclude_env))
            for name, env in cases:
                with self.subTest(name=name):
                    completed = subprocess.run(
                        [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                        capture_output=True,
                        timeout=20,
                        env=env,
                    )
                    parsed = json.loads(completed.stdout)
                    self.assertEqual(completed.returncode, 1)
                    self.assertEqual(parsed["result"], "NOT_ADMITTED")
                    self.assertIs(parsed["worktree_dirty"], True)
                    self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
                    self.assertIs(parsed["s2_admitted"], False)
                    self.assertEqual(completed.stderr, b"")
            clean = base / "clean"
            clean.mkdir()
            clean_head = init_repo(clean)
            clean_env = os.environ.copy()
            clean_env["GIT_CONFIG_COUNT"] = "1"
            clean_env["GIT_CONFIG_KEY_0"] = "status.showUntrackedFiles"
            clean_env["GIT_CONFIG_VALUE_0"] = "no"
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(clean), "--head-sha", clean_head],
                capture_output=True,
                timeout=20,
                env=clean_env,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertFalse(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(completed.stderr, b"")

    def test_home_ignore_does_not_hide_dirty_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "root"
            root.mkdir()
            head = init_repo(root)
            (root / "dirty.txt").write_text("dirty\n", encoding="utf-8")
            cases = []
            home = base / "home-gitconfig"
            home.mkdir()
            exclude = home / "exclude"
            exclude.write_text("dirty.txt\n", encoding="utf-8")
            (home / ".gitconfig").write_text(
                f"[core]\n\texcludesFile = {exclude}\n",
                encoding="utf-8",
            )
            home_env = os.environ.copy()
            home_env["HOME"] = str(home)
            home_env.pop("XDG_CONFIG_HOME", None)
            cases.append(("home-gitconfig-excludes", home_env))
            ignore_home = base / "home-ignore"
            (ignore_home / ".config" / "git").mkdir(parents=True)
            (ignore_home / ".config" / "git" / "ignore").write_text("dirty.txt\n", encoding="utf-8")
            ignore_env = os.environ.copy()
            ignore_env["HOME"] = str(ignore_home)
            ignore_env.pop("XDG_CONFIG_HOME", None)
            cases.append(("home-default-ignore", ignore_env))
            xdg = base / "xdg"
            (xdg / "git").mkdir(parents=True)
            (xdg / "git" / "ignore").write_text("dirty.txt\n", encoding="utf-8")
            xdg_env = os.environ.copy()
            xdg_env["XDG_CONFIG_HOME"] = str(xdg)
            cases.append(("xdg-ignore", xdg_env))
            for name, env in cases:
                with self.subTest(name=name):
                    completed = subprocess.run(
                        [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                        capture_output=True,
                        timeout=20,
                        env=env,
                    )
                    parsed = json.loads(completed.stdout)
                    self.assertEqual(completed.returncode, 1)
                    self.assertEqual(parsed["result"], "NOT_ADMITTED")
                    self.assertIs(parsed["worktree_dirty"], True)
                    self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
                    self.assertIs(parsed["s2_admitted"], False)
                    self.assertEqual(completed.stderr, b"")
            clean = base / "clean"
            clean.mkdir()
            clean_head = init_repo(clean)
            clean_env = os.environ.copy()
            clean_env["HOME"] = str(home)
            clean_env.pop("XDG_CONFIG_HOME", None)
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(clean), "--head-sha", clean_head],
                capture_output=True,
                timeout=20,
                env=clean_env,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertFalse(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(completed.stderr, b"")
            ignored = base / "ignored"
            ignored.mkdir()
            init_repo(ignored)
            (ignored / ".gitignore").write_text("secret.txt\n", encoding="utf-8")
            ignored_head = commit_all(ignored, "ignore")
            (ignored / "secret.txt").write_text("secret\n", encoding="utf-8")
            ignored_env = os.environ.copy()
            ignored_env["HOME"] = str(home)
            ignored_env["XDG_CONFIG_HOME"] = str(xdg)
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(ignored), "--head-sha", ignored_head],
                capture_output=True,
                timeout=20,
                env=ignored_env,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertFalse(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(completed.stderr, b"")

    def test_index_flags_do_not_hide_dirty_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for flag, name in (("--assume-unchanged", "assume-unchanged"), ("--skip-worktree", "skip-worktree")):
                with self.subTest(name=name):
                    root = base / name
                    root.mkdir()
                    init_repo(root)
                    write(root / "tracked.txt", "clean\n")
                    head = commit_all(root, "tracked")
                    subprocess.run(
                        ["git", "-C", str(root), "update-index", flag, "tracked.txt"],
                        check=True,
                        capture_output=True,
                    )
                    write(root / "tracked.txt", "changed\n")
                    status = subprocess.run(
                        ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
                        check=True,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(status.stdout, "")
                    completed = subprocess.run(
                        [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                        capture_output=True,
                        timeout=20,
                    )
                    parsed = json.loads(completed.stdout)
                    self.assertEqual(completed.returncode, 1)
                    self.assertEqual(parsed["result"], "NOT_ADMITTED")
                    self.assertIs(parsed["worktree_dirty"], True)
                    self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
                    self.assertIs(parsed["s2_admitted"], False)
                    self.assertEqual(completed.stderr, b"")
            clean = base / "flagged-clean"
            clean.mkdir()
            init_repo(clean)
            write(clean / "tracked.txt", "clean\n")
            clean_head = commit_all(clean, "tracked")
            subprocess.run(
                ["git", "-C", str(clean), "update-index", "--assume-unchanged", "tracked.txt"],
                check=True,
                capture_output=True,
            )
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(clean), "--head-sha", clean_head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertFalse(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(completed.stderr, b"")
            flagged_link = base / "flagged-link"
            flagged_link.mkdir()
            init_repo(flagged_link)
            write(flagged_link / "target.txt", "one\n")
            os.symlink("target.txt", flagged_link / "link.txt")
            flagged_link_head = commit_all(flagged_link, "link")
            subprocess.run(
                ["git", "-C", str(flagged_link), "update-index", "--assume-unchanged", "link.txt"],
                check=True,
                capture_output=True,
            )
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(flagged_link), "--head-sha", flagged_link_head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertFalse(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(completed.stderr, b"")
            dangling = base / "dangling-link"
            dangling.mkdir()
            init_repo(dangling)
            write(dangling / "target.txt", "one\n")
            os.symlink("target.txt", dangling / "link.txt")
            dangling_head = commit_all(dangling, "link")
            subprocess.run(
                ["git", "-C", str(dangling), "update-index", "--assume-unchanged", "link.txt"],
                check=True,
                capture_output=True,
            )
            (dangling / "link.txt").unlink()
            os.symlink("missing.txt", dangling / "link.txt")
            status = subprocess.run(
                ["git", "-C", str(dangling), "status", "--porcelain", "--untracked-files=all"],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(status.stdout, "")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(dangling), "--head-sha", dangling_head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertIs(parsed["worktree_dirty"], True)
            self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(completed.stderr, b"")
            gitlink = base / "flagged-gitlink"
            gitlink.mkdir()
            init_repo(gitlink)
            sub = base / "flagged-gitlink-sub"
            sub.mkdir()
            init_repo(sub)
            write(sub / "s.txt", "s\n")
            sub_head = commit_all(sub, "sub")
            subprocess.run(
                ["git", "clone", str(sub), str(gitlink / "mod")],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(gitlink), "update-index", "--add", "--cacheinfo", f"160000,{sub_head},mod"],
                check=True,
                capture_output=True,
            )
            gitlink_head = commit_all(gitlink, "gitlink")
            subprocess.run(
                ["git", "-C", str(gitlink), "update-index", "--assume-unchanged", "mod"],
                check=True,
                capture_output=True,
            )
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(gitlink), "--head-sha", gitlink_head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertFalse(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(completed.stderr, b"")
            write(gitlink / "mod" / "s.txt", "changed\n")
            status = subprocess.run(
                ["git", "-C", str(gitlink), "status", "--porcelain", "--untracked-files=all"],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(status.stdout, "")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(gitlink), "--head-sha", gitlink_head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertIs(parsed["worktree_dirty"], True)
            self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(completed.stderr, b"")

    def test_clean_filter_does_not_hide_dirty_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / ".gitattributes", "tracked.txt filter=hide\n")
            write(root / "tracked.txt", "clean\n")
            subprocess.run(
                ["git", "-C", str(root), "config", "filter.hide.clean", "sed s/dirty/clean/"],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(root), "config", "filter.hide.smudge", "cat"],
                check=True,
                capture_output=True,
            )
            head = commit_all(root, "filtered")
            write(root / "tracked.txt", "dirty\n")
            status = subprocess.run(
                ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(status.stdout, "")
            self.assertEqual((root / "tracked.txt").read_text(encoding="utf-8"), "dirty\n")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertIs(parsed["worktree_dirty"], True)
            self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(completed.stderr, b"")
            write(root / "tracked.txt", "clean\n")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertFalse(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(completed.stderr, b"")

    def test_reserved_filter_names_do_not_hide_dirty_worktree(self):
        for name in ("unset", "unspecified"):
            with self.subTest(name=name):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    init_repo(root)
                    write(root / ".gitattributes", f"tracked.txt filter={name}\n")
                    write(root / "tracked.txt", "clean\n")
                    subprocess.run(
                        ["git", "-C", str(root), "config", f"filter.{name}.clean", "sed s/dirty/clean/"],
                        check=True,
                        capture_output=True,
                    )
                    subprocess.run(
                        ["git", "-C", str(root), "config", f"filter.{name}.smudge", "cat"],
                        check=True,
                        capture_output=True,
                    )
                    head = commit_all(root, "filtered")
                    write(root / "tracked.txt", "dirty\n")
                    status = subprocess.run(
                        ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
                        check=True,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(status.stdout, "")
                    self.assertEqual((root / "tracked.txt").read_text(encoding="utf-8"), "dirty\n")
                    completed = subprocess.run(
                        [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                        capture_output=True,
                        timeout=20,
                    )
                    parsed = json.loads(completed.stdout)
                    self.assertEqual(completed.returncode, 1)
                    self.assertEqual(parsed["result"], "NOT_ADMITTED")
                    self.assertIs(parsed["worktree_dirty"], True)
                    self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
                    self.assertIs(parsed["s2_admitted"], False)
                    self.assertEqual(completed.stderr, b"")
                    write(root / "tracked.txt", "clean\n")
                    completed = subprocess.run(
                        [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                        capture_output=True,
                        timeout=20,
                    )
                    parsed = json.loads(completed.stdout)
                    self.assertEqual(completed.returncode, 1)
                    self.assertIs(parsed["worktree_dirty"], False)
                    self.assertFalse(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
                    self.assertEqual(completed.stderr, b"")

    def test_submodule_clean_filter_does_not_hide_dirty_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            sub = base / "sub"
            sub.mkdir()
            init_repo(sub)
            write(sub / ".gitattributes", "s.txt filter=hide\n")
            write(sub / "s.txt", "clean\n")
            subprocess.run(
                ["git", "-C", str(sub), "config", "filter.hide.clean", "sed s/dirty/clean/"],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(sub), "config", "filter.hide.smudge", "cat"],
                check=True,
                capture_output=True,
            )
            sub_head = commit_all(sub, "sub")
            root = base / "root"
            root.mkdir()
            init_repo(root)
            subprocess.run(
                ["git", "clone", str(sub), str(root / "mod")],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(root / "mod"), "config", "filter.hide.clean", "sed s/dirty/clean/"],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(root / "mod"), "config", "filter.hide.smudge", "cat"],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(root), "update-index", "--add", "--cacheinfo", f"160000,{sub_head},mod"],
                check=True,
                capture_output=True,
            )
            write(root / ".gitmodules", "[submodule \"mod\"]\n\tpath = mod\n\turl = ./mod\n")
            head = commit_all(root, "gitlink")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertFalse(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(completed.stderr, b"")
            write(root / "mod" / "s.txt", "dirty\n")
            status = subprocess.run(
                ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(status.stdout, "")
            self.assertEqual((root / "mod" / "s.txt").read_text(encoding="utf-8"), "dirty\n")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertIs(parsed["worktree_dirty"], True)
            self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(completed.stderr, b"")

    def test_submodule_ignore_does_not_hide_dirty_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            sub = base / "sub"
            sub.mkdir()
            init_repo(sub)
            write(sub / "s.txt", "s\n")
            sub_head = commit_all(sub, "sub")
            root = base / "root"
            root.mkdir()
            init_repo(root)
            subprocess.run(
                ["git", "clone", str(sub), str(root / "mod")],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(root), "update-index", "--add", "--cacheinfo", f"160000,{sub_head},mod"],
                check=True,
                capture_output=True,
            )
            write(root / ".gitmodules", "[submodule \"mod\"]\n\tpath = mod\n\turl = ./mod\n\tignore = all\n")
            head = commit_all(root, "gitlink")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertFalse(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(completed.stderr, b"")
            write(root / "mod" / "s.txt", "changed\n")
            status = subprocess.run(
                ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(status.stdout, "")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertIs(parsed["worktree_dirty"], True)
            self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(completed.stderr, b"")

    def test_nested_submodule_ignore_does_not_hide_dirty_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            inner = base / "inner"
            inner.mkdir()
            init_repo(inner)
            write(inner / "i.txt", "i\n")
            inner_head = commit_all(inner, "inner")
            mid = base / "mid"
            mid.mkdir()
            init_repo(mid)
            subprocess.run(
                ["git", "clone", str(inner), str(mid / "inner")],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(mid), "update-index", "--add", "--cacheinfo", f"160000,{inner_head},inner"],
                check=True,
                capture_output=True,
            )
            write(mid / ".gitmodules", "[submodule \"inner\"]\n\tpath = inner\n\turl = ./inner\n\tignore = all\n")
            mid_head = commit_all(mid, "nested")
            root = base / "root"
            root.mkdir()
            init_repo(root)
            subprocess.run(
                ["git", "clone", str(mid), str(root / "mod")],
                check=True,
                capture_output=True,
            )
            if not (root / "mod" / "inner" / "i.txt").exists():
                subprocess.run(
                    ["git", "clone", str(inner), str(root / "mod" / "inner")],
                    check=True,
                    capture_output=True,
                )
            subprocess.run(
                ["git", "-C", str(root), "update-index", "--add", "--cacheinfo", f"160000,{mid_head},mod"],
                check=True,
                capture_output=True,
            )
            write(root / ".gitmodules", "[submodule \"mod\"]\n\tpath = mod\n\turl = ./mod\n\tignore = all\n")
            head = commit_all(root, "gitlink")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertFalse(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(completed.stderr, b"")
            write(root / "mod" / "inner" / "i.txt", "changed\n")
            status = subprocess.run(
                ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(status.stdout, "")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertIs(parsed["worktree_dirty"], True)
            self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(completed.stderr, b"")

    def test_autocrlf_checkout_does_not_hide_dirty_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            tracked = root / "tracked.txt"
            tracked.write_bytes(b"clean\n")
            head = commit_all(root, "lf")
            subprocess.run(
                ["git", "-C", str(root), "config", "core.autocrlf", "true"],
                check=True,
                capture_output=True,
            )
            tracked.unlink()
            subprocess.run(
                ["git", "-C", str(root), "checkout", "--", "tracked.txt"],
                check=True,
                capture_output=True,
            )
            status = subprocess.run(
                ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(status.stdout, "")
            self.assertEqual(tracked.read_bytes(), b"clean\r\n")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertIs(parsed["worktree_dirty"], True)
            self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(completed.stderr, b"")
            subprocess.run(
                ["git", "-C", str(root), "config", "core.autocrlf", "false"],
                check=True,
                capture_output=True,
            )
            tracked.unlink()
            subprocess.run(
                ["git", "-C", str(root), "checkout", "--", "tracked.txt"],
                check=True,
                capture_output=True,
            )
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertFalse(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(completed.stderr, b"")

    def test_ident_checkout_does_not_hide_dirty_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / ".gitattributes", "tracked.txt ident\n")
            write(root / "tracked.txt", "$Id$\n")
            head = commit_all(root, "ident")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertFalse(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(completed.stderr, b"")
            (root / "tracked.txt").unlink()
            subprocess.run(
                ["git", "-C", str(root), "checkout", "--", "tracked.txt"],
                check=True,
                capture_output=True,
            )
            status = subprocess.run(
                ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(status.stdout, "")
            self.assertNotEqual((root / "tracked.txt").read_text(encoding="utf-8"), "$Id$\n")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertIs(parsed["worktree_dirty"], True)
            self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(completed.stderr, b"")

    def test_working_tree_encoding_checkout_does_not_hide_dirty_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / ".gitattributes", "tracked.txt working-tree-encoding=UTF-16\n")
            (root / "tracked.txt").write_bytes("你好\n".encode("utf-16"))
            head = commit_all(root, "encoding")
            (root / "tracked.txt").unlink()
            subprocess.run(
                ["git", "-C", str(root), "checkout", "--", "tracked.txt"],
                check=True,
                capture_output=True,
            )
            status = subprocess.run(
                ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(status.stdout, "")
            self.assertNotEqual((root / "tracked.txt").read_bytes(), "你好\n".encode("utf-8"))
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertIs(parsed["worktree_dirty"], True)
            self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(completed.stderr, b"")

    def test_index_flags_do_not_hide_chmod(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            tracked = root / "tracked.txt"
            write(tracked, "clean\n")
            os.chmod(tracked, 0o644)
            subprocess.run(
                ["git", "-C", str(root), "config", "core.filemode", "true"],
                check=True,
                capture_output=True,
            )
            head = commit_all(root, "tracked")
            subprocess.run(
                ["git", "-C", str(root), "update-index", "--assume-unchanged", "tracked.txt"],
                check=True,
                capture_output=True,
            )
            os.chmod(tracked, 0o755)
            status = subprocess.run(
                ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(status.stdout, "")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertIs(parsed["worktree_dirty"], True)
            self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(completed.stderr, b"")
            os.chmod(tracked, 0o644)
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertFalse(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(completed.stderr, b"")

    def test_index_flags_chmod_uses_literal_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            globbed = root / "a?"
            other = root / "a!"
            write(globbed, "q\n")
            write(other, "bang\n")
            os.chmod(globbed, 0o644)
            os.chmod(other, 0o755)
            subprocess.run(
                ["git", "-C", str(root), "config", "core.filemode", "true"],
                check=True,
                capture_output=True,
            )
            head = commit_all(root, "glob")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertFalse(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(completed.stderr, b"")
            subprocess.run(
                ["git", "-C", str(root), "update-index", "--assume-unchanged", "a?"],
                check=True,
                capture_output=True,
            )
            os.chmod(globbed, 0o755)
            status = subprocess.run(
                ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(status.stdout, "")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertIs(parsed["worktree_dirty"], True)
            self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(completed.stderr, b"")

    def test_symlink_parent_does_not_hide_dirty_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "dir" / "f.txt", "f\n")
            write(root / "link", "target\n")
            (root / "tracked-link").symlink_to("link")
            head = commit_all(root, "tracked")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertFalse(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(completed.stderr, b"")
            write(root / ".gitignore", "dir\nother/\n")
            head = commit_all(root, "ignore")
            subprocess.run(
                ["git", "-C", str(root), "update-index", "--assume-unchanged", "dir/f.txt"],
                check=True,
                capture_output=True,
            )
            (root / "other").mkdir()
            write(root / "other" / "f.txt", "f\n")
            shutil.rmtree(root / "dir")
            (root / "dir").symlink_to("other")
            status = subprocess.run(
                ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(status.stdout, "")
            self.assertTrue((root / "dir").is_symlink())
            self.assertEqual((root / "dir" / "f.txt").read_text(encoding="utf-8"), "f\n")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertIs(parsed["worktree_dirty"], True)
            self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(completed.stderr, b"")
            (root / "dir").unlink()
            write(root / "dir" / "f.txt", "f\n")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertFalse(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(completed.stderr, b"")

    def test_symlink_gitlink_does_not_hide_dirty_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            sub = base / "sub"
            sub.mkdir()
            init_repo(sub)
            write(sub / "s.txt", "s\n")
            sub_head = commit_all(sub, "sub")
            root = base / "root"
            root.mkdir()
            init_repo(root)
            subprocess.run(
                ["git", "clone", str(sub), str(root / "mod")],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(root), "update-index", "--add", "--cacheinfo", f"160000,{sub_head},mod"],
                check=True,
                capture_output=True,
            )
            write(root / ".gitmodules", "[submodule \"mod\"]\n\tpath = mod\n\turl = ./mod\n\tignore = all\n")
            head = commit_all(root, "gitlink")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertFalse(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(completed.stderr, b"")
            replacement = base / "replacement"
            subprocess.run(
                ["git", "clone", str(sub), str(replacement)],
                check=True,
                capture_output=True,
            )
            shutil.rmtree(root / "mod")
            (root / "mod").symlink_to(replacement)
            status = subprocess.run(
                ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(status.stdout, "")
            self.assertTrue((root / "mod").is_symlink())
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertIs(parsed["worktree_dirty"], True)
            self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(completed.stderr, b"")
            (root / "mod").unlink()
            subprocess.run(
                ["git", "clone", str(sub), str(root / "mod")],
                check=True,
                capture_output=True,
            )
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertFalse(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(completed.stderr, b"")

    def test_symlink_gitlink_status_failure_keeps_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            sub = base / "sub"
            sub.mkdir()
            init_repo(sub)
            write(sub / "i.txt", "i\n")
            commit_all(sub, "inner")
            inner_head = subprocess.run(
                ["git", "-C", str(sub), "rev-parse", "HEAD"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            root = base / "repo"
            root.mkdir()
            init_repo(root)
            write(root / "p.txt", "p\n")
            commit_all(root, "parent")
            subprocess.run(
                ["git", "clone", str(sub), str(root / "mod")],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(root),
                    "update-index",
                    "--add",
                    "--cacheinfo",
                    f"160000,{inner_head},mod",
                ],
                check=True,
                capture_output=True,
            )
            write(root / ".gitmodules", "[submodule \"mod\"]\n\tpath = mod\n\turl = ./mod\n")
            head = commit_all(root, "gitlink")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertEqual(completed.stderr, b"")
            replacement = base / "replacement"
            subprocess.run(
                ["git", "clone", str(sub), str(replacement)],
                check=True,
                capture_output=True,
            )
            shutil.rmtree(root / "mod")
            (root / "mod").symlink_to(replacement)
            status = subprocess.run(
                ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(status.returncode, 128)
            self.assertTrue((root / "mod").is_symlink())
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertIs(parsed["worktree_dirty"], True)
            self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(sorted(parsed["gates"]), ["S2-01", "S2-02", "S2-03", "S2-04", "S2-05", "S2-06", "S2-07", "S2-08"])
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(completed.stderr, b"")
            (root / "mod").unlink()
            subprocess.run(
                ["git", "clone", str(sub), str(root / "mod")],
                check=True,
                capture_output=True,
            )
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertEqual(completed.stderr, b"")
            (root / ".git" / "index").write_bytes(b"not an index")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 5)
            self.assertEqual(parsed["result"], "INPUT_ERROR")
            self.assertEqual(parsed["reason"], "git status failed")
            self.assertEqual(completed.stderr, b"")

    def test_nested_symlink_gitlink_status_failure_keeps_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            inner = base / "inner"
            inner.mkdir()
            init_repo(inner)
            write(inner / "i.txt", "i\n")
            commit_all(inner, "inner")
            inner_head = subprocess.run(
                ["git", "-C", str(inner), "rev-parse", "HEAD"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            mid = base / "mid"
            mid.mkdir()
            init_repo(mid)
            write(mid / "m.txt", "m\n")
            commit_all(mid, "mid")
            subprocess.run(
                ["git", "clone", str(inner), str(mid / "nest")],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(mid),
                    "update-index",
                    "--add",
                    "--cacheinfo",
                    f"160000,{inner_head},nest",
                ],
                check=True,
                capture_output=True,
            )
            write(mid / ".gitmodules", "[submodule \"nest\"]\n\tpath = nest\n\turl = ./nest\n")
            commit_all(mid, "nest")
            mid_head = subprocess.run(
                ["git", "-C", str(mid), "rev-parse", "HEAD"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            root = base / "repo"
            root.mkdir()
            init_repo(root)
            write(root / "p.txt", "p\n")
            commit_all(root, "parent")
            subprocess.run(
                ["git", "clone", str(mid), str(root / "mod")],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "clone", str(inner), str(root / "mod" / "nest")],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(root),
                    "update-index",
                    "--add",
                    "--cacheinfo",
                    f"160000,{mid_head},mod",
                ],
                check=True,
                capture_output=True,
            )
            write(root / ".gitmodules", "[submodule \"mod\"]\n\tpath = mod\n\turl = ./mod\n")
            head = commit_all(root, "gitlink")
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertEqual(completed.stderr, b"")
            replacement = base / "replacement"
            subprocess.run(
                ["git", "clone", str(inner), str(replacement)],
                check=True,
                capture_output=True,
            )
            shutil.rmtree(root / "mod" / "nest")
            (root / "mod" / "nest").symlink_to(replacement)
            status = subprocess.run(
                ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(status.returncode, 128)
            self.assertTrue((root / "mod" / "nest").is_symlink())
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertEqual(parsed["result"], "NOT_ADMITTED")
            self.assertIs(parsed["worktree_dirty"], True)
            self.assertTrue(any(item["finding"] == "dirty_worktree" for item in parsed["findings"]))
            self.assertEqual(sorted(parsed["gates"]), ["S2-01", "S2-02", "S2-03", "S2-04", "S2-05", "S2-06", "S2-07", "S2-08"])
            self.assertIs(parsed["s2_admitted"], False)
            self.assertEqual(completed.stderr, b"")
            (root / "mod" / "nest").unlink()
            subprocess.run(
                ["git", "clone", str(inner), str(root / "mod" / "nest")],
                check=True,
                capture_output=True,
            )
            completed = subprocess.run(
                [sys.executable, str(CHECK), "--root", str(root), "--head-sha", head],
                capture_output=True,
                timeout=20,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 1)
            self.assertIs(parsed["worktree_dirty"], False)
            self.assertEqual(completed.stderr, b"")

    def test_fifo_loader_files_exit_five(self):
        loop = CHECK.parents[1] / "loop_closure"
        for name in ("detect.py", "map_coverage.py"):
            with self.subTest(name=name):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    init_repo(root)
                    dest_check = root / "capabilities" / "s2_admission" / "check.py"
                    dest_loop = root / "capabilities" / "loop_closure"
                    dest_check.parent.mkdir(parents=True, exist_ok=True)
                    dest_loop.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(CHECK, dest_check)
                    shutil.copy2(loop / "map_coverage.py", dest_loop / "map_coverage.py")
                    shutil.copy2(loop / "detect.py", dest_loop / "detect.py")
                    head = commit_all(root)
                    target = dest_loop / name
                    target.unlink()
                    os.mkfifo(target)
                    code, out, err = run_cli(
                        ["--root", str(root), "--head-sha", head],
                        check=dest_check,
                        timeout=3,
                    )
                    parsed = json.loads(out)
                    self.assertEqual(code, 5)
                    self.assertEqual(parsed["result"], "INPUT_ERROR")
                    self.assertIs(parsed["s2_admitted"], False)
                    self.assertIsNone(parsed["evidence_stage"])
                    self.assertIsNone(parsed["effective_stage"])
                    self.assertIn("regular file", parsed["reason"])
                    self.assertEqual(err, b"")
                    self.assertNotIn(b"Traceback", err)


if __name__ == "__main__":
    unittest.main()
