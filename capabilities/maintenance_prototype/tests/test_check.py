import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECK = os.path.join(BASE, "check.py")
EXAMPLE = os.path.join(BASE, "example", "prototype.json")
REPO_ROOT = os.path.abspath(os.path.join(BASE, "..", ".."))
REQUIRED_IDS = {"author-role-spoof", "outer-pass-inner-fail",
               "cross-missing-evidence", "unasserted-promotion"}


def run_check(path):
    return subprocess.run([sys.executable, CHECK, path], capture_output=True, text=True)


def load_example():
    with open(EXAMPLE, encoding="utf-8") as f:
        return json.load(f)


def write_tmp(doc):
    fd, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)
    return path


class ContractTests(unittest.TestCase):
    def test_example_passes(self):
        r = run_check(EXAMPLE)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out["verdict"], "PASS")
        self.assertEqual(out["scope"], "document-and-boundary-only")
        self.assertEqual(out["counterexamples"], 4)

    def test_wrong_schema_version(self):
        doc = load_example()
        doc["schema_version"] = "maintenance-prototype/v2"
        r = run_check(write_tmp(doc))
        self.assertEqual(r.returncode, 2)

    def test_not_exactly_four_counterexamples(self):
        doc = load_example()
        doc["counterexamples"] = doc["counterexamples"][:3]
        self.assertEqual(run_check(write_tmp(doc)).returncode, 2)

    def test_unknown_field_rejected(self):
        doc = load_example()
        doc["extra"] = 1
        self.assertEqual(run_check(write_tmp(doc)).returncode, 2)

    def test_duplicate_json_key_rejected(self):
        with open(EXAMPLE, encoding="utf-8") as f:
            raw = f.read()
        raw = raw.replace("{\n \"schema_version\"", "{\"schema_version\": \"x\",\n \"schema_version\"", 1)
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(raw)
        self.assertEqual(run_check(path).returncode, 2)

    def test_red_with_zero_exit_rejected(self):
        doc = load_example()
        doc["counterexamples"][0]["red"]["exit_code"] = 0
        self.assertEqual(run_check(write_tmp(doc)).returncode, 2)

    def test_green_with_nonzero_exit_rejected(self):
        doc = load_example()
        doc["counterexamples"][1]["green"]["exit_code"] = 1
        self.assertEqual(run_check(write_tmp(doc)).returncode, 2)

    def test_missing_red_or_green_rejected(self):
        doc = load_example()
        del doc["counterexamples"][2]["red"]
        self.assertEqual(run_check(write_tmp(doc)).returncode, 2)

    def test_bad_digest_rejected(self):
        doc = load_example()
        doc["counterexamples"][0]["green"]["stdout_sha256"] = "ZZ" + "0" * 62
        self.assertEqual(run_check(write_tmp(doc)).returncode, 2)

    def test_incident_unknown_counterexample_rejected(self):
        doc = load_example()
        doc["incidents"][0]["counterexample"] = "no-such-hazard"
        self.assertEqual(run_check(write_tmp(doc)).returncode, 2)

    def test_relative_retention_repo_rejected(self):
        doc = load_example()
        doc["retention"]["repo"] = "../retention.git"
        self.assertEqual(run_check(write_tmp(doc)).returncode, 2)


class BoundaryTests(unittest.TestCase):
    def test_retention_repo_inside_working_repo_rejected(self):
        doc = load_example()
        doc["retention"]["repo"] = os.path.join(REPO_ROOT, "retention.git")
        r = run_check(write_tmp(doc))
        self.assertEqual(r.returncode, 1, r.stdout)

    def test_retention_repo_sibling_of_repo_root_passes(self):
        # git 根父目录下的兄弟绝对路径：必须 PASS；若 repo_root 退回三级上移，本用例变红
        doc = load_example()
        sibling = os.path.join(os.path.dirname(REPO_ROOT),
                               os.path.basename(REPO_ROOT) + "-retention-sibling.git")
        doc["retention"]["repo"] = sibling
        self.assertEqual(run_check(write_tmp(doc)).returncode, 0)

    def test_retention_repo_outside_repo_passes(self):
        doc = load_example()
        outside = os.path.join(tempfile.mkdtemp(prefix="retention-outside-"), "retention.git")
        doc["retention"]["repo"] = outside
        self.assertEqual(run_check(write_tmp(doc)).returncode, 0)

    def test_no_retention_directory_in_repo(self):
        found = []
        seen = set()
        stack = [REPO_ROOT]
        while stack:
            directory = stack.pop()
            real = os.path.realpath(directory)
            if real in seen:
                continue
            seen.add(real)
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.name == ".git" or not entry.is_dir(follow_symlinks=True):
                        continue
                    target = os.path.basename(os.path.realpath(entry.path))
                    if entry.name == "retention" or target == "retention":
                        found.append(entry.path)
                        continue
                    stack.append(entry.path)
        self.assertEqual(found, [])

    def test_retention_dir_inside_repo_rejected_by_check(self):
        probe = os.path.join(REPO_ROOT, "retention")
        os.mkdir(probe)
        try:
            r = run_check(EXAMPLE)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("retention directory found", r.stdout)
        finally:
            os.rmdir(probe)
        self.assertEqual(run_check(EXAMPLE).returncode, 0)

    def test_retention_dir_behind_symlink_rejected_by_check(self):
        outside = tempfile.mkdtemp(prefix="retention-alias-")
        challenge = os.path.join(outside, "retention")
        os.mkdir(challenge)
        marker = os.path.join(challenge, "secret.txt")
        with open(marker, "w", encoding="utf-8") as handle:
            handle.write("do-not-copy\n")
        alias = os.path.join(REPO_ROOT, "retention-alias-probe")
        os.symlink(outside, alias)
        try:
            r = run_check(EXAMPLE)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("retention directory found", r.stdout)
            self.assertIn("retention-alias-probe", r.stdout)
            self.assertNotIn("do-not-copy", r.stdout)
            self.assertNotIn("do-not-copy", r.stderr)
        finally:
            os.unlink(alias)
            os.unlink(marker)
            os.rmdir(challenge)
            os.rmdir(outside)
        self.assertEqual(run_check(EXAMPLE).returncode, 0)

    def test_symlink_to_retention_directory_itself_rejected(self):
        outside = tempfile.mkdtemp(prefix="retention-direct-")
        challenge = os.path.join(outside, "retention")
        os.mkdir(challenge)
        marker = os.path.join(challenge, "secret.txt")
        with open(marker, "w", encoding="utf-8") as handle:
            handle.write("do-not-copy\n")
        alias = os.path.join(REPO_ROOT, "retention-direct-probe")
        nested = os.path.join(REPO_ROOT, "retention-nested-probe")
        os.mkdir(nested)
        link = os.path.join(nested, "link")
        os.symlink(challenge, alias)
        os.symlink(challenge, link)
        try:
            r = run_check(EXAMPLE)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("retention directory found", r.stdout)
            self.assertNotIn("do-not-copy", r.stdout)
            self.assertNotIn("do-not-copy", r.stderr)
        finally:
            os.unlink(alias)
            os.unlink(link)
            os.rmdir(nested)
            os.unlink(marker)
            os.rmdir(challenge)
            os.rmdir(outside)
        self.assertEqual(run_check(EXAMPLE).returncode, 0)

    def test_symlink_cycle_without_retention_still_passes(self):
        outside = tempfile.mkdtemp(prefix="retention-cycle-")
        alias = os.path.join(REPO_ROOT, "retention-cycle-probe")
        os.symlink(outside, alias)
        os.symlink(REPO_ROOT, os.path.join(outside, "back"))
        try:
            r = run_check(EXAMPLE)
            self.assertEqual(r.returncode, 0, r.stdout)
        finally:
            os.unlink(os.path.join(outside, "back"))
            os.unlink(alias)
            os.rmdir(outside)

    def test_retention_scan_budget_fails_closed(self):
        sys.path.insert(0, BASE)
        import check
        outside = tempfile.mkdtemp(prefix="retention-budget-")
        for index in range(check.MAX_RETENTION_SCAN_DIRS + 1):
            os.mkdir(os.path.join(outside, "d%d" % index))
        alias = os.path.join(REPO_ROOT, "retention-budget-probe")
        os.symlink(outside, alias)
        try:
            r = run_check(EXAMPLE)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("retention scan incomplete", r.stdout)
        finally:
            os.unlink(alias)
            for name in os.listdir(outside):
                os.rmdir(os.path.join(outside, name))
            os.rmdir(outside)
        self.assertEqual(run_check(EXAMPLE).returncode, 0)

    def test_unreadable_directory_fails_retention_scan(self):
        blocked = os.path.join(REPO_ROOT, "retention-blocked-probe")
        os.mkdir(blocked)
        os.chmod(blocked, 0)
        try:
            r = run_check(EXAMPLE)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("retention scan incomplete", r.stdout)
        finally:
            os.chmod(blocked, 0o700)
            os.rmdir(blocked)
        self.assertEqual(run_check(EXAMPLE).returncode, 0)

    def test_symlink_without_retention_still_passes(self):
        outside = tempfile.mkdtemp(prefix="retention-plain-")
        alias = os.path.join(REPO_ROOT, "retention-plain-probe")
        os.symlink(outside, alias)
        try:
            r = run_check(EXAMPLE)
            self.assertEqual(r.returncode, 0, r.stdout)
        finally:
            os.unlink(alias)
            os.rmdir(outside)


class FrozenIdTests(unittest.TestCase):
    def test_replaced_counterexample_ids_rejected(self):
        doc = load_example()
        for i, cid in enumerate(sorted(REQUIRED_IDS)):
            doc["counterexamples"][i]["id"] = "other-%d" % i
            doc["incidents"][0]["counterexample"] = "other-0"
        self.assertEqual(run_check(write_tmp(doc)).returncode, 2)

    def test_missing_one_frozen_id_rejected(self):
        doc = load_example()
        doc["counterexamples"][0]["id"] = "extra-fifth"
        doc["incidents"][0]["counterexample"] = "outer-pass-inner-fail"  # 仍指向存在的冻结 id
        r = run_check(write_tmp(doc))
        self.assertEqual(r.returncode, 2)
        self.assertIn("frozen", r.stdout)


class RealAssertionTests(unittest.TestCase):
    """红绿两端真实断言：复跑 example 回执里的命令，核对退出码与字节摘要。"""

    def receipts(self):
        doc = load_example()
        items = []
        for cx in doc["counterexamples"]:
            items.append(("red", cx["red"]))
            items.append(("green", cx["green"]))
        for inc in doc["incidents"]:
            items.append(("incident-green", inc["green"]))
        return items

    def test_red_really_fails_and_green_really_passes(self):
        for kind, receipt in self.receipts():
            p = subprocess.run(receipt["argv"], capture_output=True, cwd=os.path.join(BASE, "example"))
            if kind == "red":
                self.assertNotEqual(p.returncode, 0, receipt["argv"])
            else:
                self.assertEqual(p.returncode, 0, receipt["argv"])
            self.assertEqual(hashlib.sha256(p.stdout).hexdigest(), receipt["stdout_sha256"],
                             "%s stdout digest" % kind)
            self.assertEqual(hashlib.sha256(p.stderr).hexdigest(), receipt["stderr_sha256"],
                             "%s stderr digest" % kind)

    def test_document_bytes_stable(self):
        # 文档自恰：example 原样可再通过检查（防止手改文档后未复跑）
        self.assertEqual(run_check(EXAMPLE).returncode, 0)

    def test_symlink_prototype_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "prototype.json")
            with open(EXAMPLE, "rb") as src, open(target, "wb") as dst:
                dst.write(src.read())
            with open(target, "rb") as handle:
                before = handle.read()
            link = os.path.join(tmp, "proto-link.json")
            os.symlink(target, link)
            r = run_check(link)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            out = json.loads(r.stdout)
            self.assertEqual(out["verdict"], "FAIL")
            self.assertIn("symbolic link", out["reason"])
            with open(target, "rb") as handle:
                self.assertEqual(handle.read(), before)
            parent = os.path.join(tmp, "parent-real")
            os.makedirs(parent)
            nested = os.path.join(parent, "prototype.json")
            with open(EXAMPLE, "rb") as src, open(nested, "wb") as dst:
                dst.write(src.read())
            alias = os.path.join(tmp, "parent-link")
            os.symlink(parent, alias)
            r = run_check(os.path.join(alias, "prototype.json"))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_version_prints_v1_and_readme_sha256(self):
        r = subprocess.run([sys.executable, CHECK, "--version"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out["version"], "v1")
        readme = os.path.join(BASE, "README.md")
        with open(readme, "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()
        self.assertEqual(out["readme_sha256"], digest)

    def test_version_refuses_symlink_and_fifo_readme(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = os.path.join(tmp, "maintenance_prototype")
            os.makedirs(cap)
            for name in ("check.py", "README.md"):
                with open(os.path.join(BASE, name), "rb") as src, open(os.path.join(cap, name), "wb") as dst:
                    dst.write(src.read())
            check = os.path.join(cap, "check.py")
            readme = os.path.join(cap, "README.md")
            with open(readme, "rb") as handle:
                original = handle.read()
            outside = os.path.join(tmp, "outside-README.md")
            with open(outside, "wb") as handle:
                handle.write(original)
            os.remove(readme)
            os.symlink(outside, readme)
            proc = subprocess.run(
                [sys.executable, check, "--version"],
                capture_output=True, text=True, timeout=3,
            )
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["verdict"], "FAIL")
            self.assertIn("symbolic link", out["reason"])
            self.assertNotIn("Traceback", proc.stderr)
            with open(outside, "rb") as handle:
                self.assertEqual(handle.read(), original)
            os.remove(readme)
            os.mkfifo(readme)
            holder = os.open(readme, os.O_RDWR | os.O_NONBLOCK)
            try:
                proc = subprocess.run(
                    [sys.executable, check, "--version"],
                    capture_output=True, text=True, timeout=3,
                )
            finally:
                os.close(holder)
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["verdict"], "FAIL")
            self.assertIn("regular file", out["reason"])
            self.assertNotIn("Traceback", proc.stderr)

    def test_fifo_and_deep_prototype_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            fifo = os.path.join(tmp, "proto.fifo")
            os.mkfifo(fifo)
            r = run_check(fifo)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            deep = os.path.join(tmp, "deep.json")
            with open(deep, "w", encoding="utf-8") as handle:
                handle.write("[" * 65 + "]" * 65)
            r = run_check(deep)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            out = json.loads(r.stdout)
            self.assertIn("nested too deeply", out["reason"])
            self.assertNotIn("Traceback", r.stderr)


if __name__ == "__main__":
    unittest.main()
