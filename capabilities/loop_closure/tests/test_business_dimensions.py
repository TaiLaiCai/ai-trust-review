"""S2-05: six dimension words are not files, and a hash command is not a business run.

The files are read. The command text is not executed. Exit 0 does not count
a streak and does not write a stage.
"""
import base64
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
import time
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "business_dimensions.py"
spec = importlib.util.spec_from_file_location("business_dimensions", SCRIPT)
dims = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dims)

ROLES = ("source", "uncertainty", "boundary", "handoff", "evidence", "challenge", "artifact", "rerun")


def cite(root, name, text):
    path = root / name
    path.write_text(text, encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return f"{name} {digest}"


def plant_scripts(root, command):
    texts = [command]
    compact = "".join(command.split())
    if re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", compact) and len(compact) >= 8:
        pad = (-len(compact)) % 4
        if pad != 3:
            try:
                texts.append(base64.b64decode(compact + ("=" * pad), validate=True).decode("utf-8"))
            except (ValueError, UnicodeError):
                pass
    if re.fullmatch(r"[0-9A-Fa-f]+", compact) and len(compact) >= 8 and len(compact) % 2 == 0:
        try:
            texts.append(bytes.fromhex(compact).decode("utf-8"))
        except (ValueError, UnicodeError):
            pass
    for text in texts:
        _plant_script_paths(root, text)


def _plant_script_paths(root, command):
    for match in re.findall(r"[\w./-]+\.(?:py|js|sh|pl|rb|php)", command):
        if match.startswith("/") or ".." in match.split("/"):
            continue
        relative = match[2:] if match.startswith("./") else match
        path = root.joinpath(*[part for part in relative.split("/") if part and part != "."])
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("def main():\n    value = len(\"pack\")\n    return value\n", encoding="utf-8")


def event(root, task_id, command, texts=None):
    plant_scripts(root, command)
    texts = {} if texts is None else texts
    body = {"task_id": task_id, "command": command, "dimensions": {}}
    for role in ROLES:
        body_role = role
        if role in ("artifact", "rerun"):
            body[role] = cite(root, f"{task_id}-{role}.txt", texts.get(role, role + "\n"))
        else:
            body["dimensions"][body_role] = cite(
                root, f"{task_id}-{role}.txt", texts.get(role, role + "\n"),
            )
    return body


def parsed(events, root):
    raw = json.dumps({
        "schema_version": "business-dimensions/v1",
        "events": events,
    }).encode()
    code, body = dims.assess_business_dimensions(raw, root=root)
    return code, json.loads(body)


class BusinessDimensionsTest(unittest.TestCase):
    def test_a_noop_source_is_not_a_dimension(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            body = event(root, "pack-1", "python3 tools/pack.py")
            script = root / "const.py"
            script.write_text("def main():\n    return 1\n", encoding="utf-8")
            digest = hashlib.sha256(script.read_bytes()).hexdigest()
            body["dimensions"]["source"] = f"const.py {digest}"
            code, loaded = parsed([body], root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "dimension_noop", "detail": "pack-1 source"}, loaded["findings"])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        self.assertFalse(loaded["command_executed"])
        self.assertNotIn("evidence_stage", loaded)

    def test_six_files_do_not_count_a_real_task(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / "ran"
            code, loaded = parsed([event(root, "pack-1", f"python3 tools/pack.py {marker}")], root)
            self.assertFalse(marker.exists())
        self.assertEqual(code, 0)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["event_count"], 1)
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        self.assertEqual(loaded["business_pass"], "NOT_TESTED")
        self.assertFalse(loaded["counted"])
        self.assertFalse(loaded["command_executed"])
        self.assertEqual(len(loaded["observed"]), 8)
        self.assertNotIn("evidence_stage", loaded)
        self.assertNotIn("effective_stage", loaded)

    def test_an_unread_script_is_not_a_business_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / "ran"
            item = event(root, "pack-1", f"python3 tools/pack.py {marker}")
            (root / "tools" / "pack.py").unlink()
            code, loaded = parsed([item], root)
            self.assertEqual(code, 1)
            self.assertIn({"finding": "command_script_absent", "detail": "pack-1"}, loaded["findings"])
            self.assertFalse(marker.exists())
            self.assertFalse(loaded["command_executed"])
            self.assertEqual(loaded["s2_05"], "NOT_TESTED")
            for name, text, finding in (
                ("blank.py", " \n", "command_script_blank"),
                ("status.py", "PASS\n", "command_script_status"),
            ):
                script = root / "tools" / name
                script.write_text(text, encoding="utf-8")
                code, loaded = parsed([event(root, "pack-1", f"python3 tools/{name}")], root)
                dumped = json.dumps(loaded, ensure_ascii=False)
                self.assertEqual(code, 1, name)
                self.assertIn({"finding": finding, "detail": "pack-1"}, loaded["findings"])
                if name == "status.py":
                    self.assertNotIn("已生效", dumped)
                self.assertFalse(loaded["command_executed"])
                self.assertEqual(loaded["s2_05"], "NOT_TESTED")
            script = root / "tools" / "real.py"
            script.write_text("def main():\n    value = len(\"pack\")\n    return value\n", encoding="utf-8")
            code, loaded = parsed([event(root, "pack-1", "python3 tools/real.py")], root)
            self.assertEqual(code, 0, loaded)
            self.assertEqual(loaded["findings"], [])
            self.assertEqual(loaded["s2_05"], "NOT_TESTED")
            self.assertFalse(loaded["command_executed"])
            shell = event(root, "pack-1", f"sh tools/run.sh {marker}")
            (root / "tools" / "run.sh").unlink()
            code, loaded = parsed([shell], root)
            self.assertEqual(code, 1)
            self.assertIn({"finding": "command_script_absent", "detail": "pack-1"}, loaded["findings"])
            self.assertFalse(marker.exists())
            self.assertFalse(loaded["command_executed"])
            self.assertEqual(loaded["s2_05"], "NOT_TESTED")
            kept = root / "tools" / "run.sh"
            kept.write_text("set -e\n", encoding="utf-8")
            code, loaded = parsed([event(root, "pack-1", "bash tools/run.sh")], root)
            self.assertEqual(code, 0, loaded)
            self.assertEqual(loaded["findings"], [])
            self.assertEqual(loaded["s2_05"], "NOT_TESTED")
            self.assertFalse(loaded["command_executed"])
            missing = root / "tools" / "noop.pl"
            item = event(root, "pack-1", "perl tools/noop.pl")
            missing.unlink()
            code, loaded = parsed([item], root)
            self.assertEqual(code, 1)
            self.assertIn({"finding": "command_script_absent", "detail": "pack-1"}, loaded["findings"])
            missing.write_text("1;\n", encoding="utf-8")
            code, loaded = parsed([event(root, "pack-1", "perl tools/noop.pl")], root)
            self.assertEqual(code, 0, loaded)
            self.assertEqual(loaded["findings"], [])
            self.assertEqual(loaded["s2_05"], "NOT_TESTED")
            self.assertFalse(loaded["command_executed"])

    def test_a_blank_file_is_not_a_dimension(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            item = event(root, "pack-1", "python3 tools/pack.py", {"artifact": " \n"})
            code, loaded = parsed([item], root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "dimension_blank", "detail": "pack-1 artifact"}, loaded["findings"])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        self.assertFalse(loaded["counted"])
        self.assertFalse(loaded["command_executed"])

    def test_a_status_file_is_not_a_dimension(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            item = event(root, "pack-1", "python3 tools/pack.py", {"artifact": "已生效\n"})
            code, loaded = parsed([item], root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "dimension_status", "detail": "pack-1 artifact"}, loaded["findings"])
        self.assertFalse(loaded["command_executed"])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        self.assertNotIn("已生效", json.dumps(loaded, ensure_ascii=False))

    def test_a_pass_word_is_not_a_dimension_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            item = event(root, "pack-1", "python3 tools/pack.py")
            item["dimensions"]["source"] = "PASS"
            code, loaded = parsed([item], root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "dimension_not_file", "detail": "pack-1 source"}, loaded["findings"])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        self.assertFalse(loaded["counted"])

    def test_a_hash_or_unit_test_command_is_not_a_business_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed([event(root, "hash-1", "sha256sum notes.txt")], root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "not_a_business_command", "detail": "hash-1"}, loaded["findings"])
        self.assertFalse(loaded["command_executed"])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed([event(root, "test-1", "python3 -m unittest")], root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "not_a_business_command", "detail": "test-1"}, loaded["findings"])
        for command in (
            "go test ./...", "cargo test", "make test", "pnpm test", "tox",
            "mypy src", "pyright", "flake8 .", "cargo clippy", "black --check .",
            "echo done", "printf ok", "true", "false", "command echo done",
            "sh -c 'echo done'", "bash -lc 'true'", "sudo sh -c 'false'",
            "env sh -c 'printf ok'", "sh -c \"sh -c 'echo done'\"",
            "sh -c ':'", "bash -lc ':'", "sudo sh -c ':'",
            "python3 -c 'print(1)'", "python -c 'print(1)'",
            "python3 -mpytest", "python3 -munittest", "python -m pytest",
            "command python3 -c 'print(1)'", "sudo python3 -c 'print(1)'",
            "sh -c \"python3 -c 'print(1)'\"",
            "node -e 'console.log(1)'", "node --eval 'console.log(1)'",
            "perl -e 'print 1'", "ruby -e 'puts 1'", "php -r 'echo 1;'",
            "sh -c \"node -e 'console.log(1)'\"",
        ):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                marker = root / "ran"
                code, loaded = parsed(
                    [event(root, "other-1", f"{command}; touch {marker}")], root,
                )
                self.assertEqual(code, 1, command)
                self.assertIn(
                    {"finding": "not_a_business_command", "detail": "other-1"},
                    loaded["findings"],
                )
                self.assertFalse(loaded["command_executed"])
                self.assertFalse(marker.exists())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed([event(root, "empty-1", "sh -c ''")], root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "not_a_business_command", "detail": "empty-1"}, loaded["findings"])
        self.assertFalse(loaded["command_executed"])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        for inner in ("echo done", "true", "sh -c 'echo done'"):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                marker = root / "ran"
                raw = f"{inner}; touch {marker}".encode()
                padded = base64.b64encode(raw).decode("ascii")
                for blob in (padded, padded.rstrip("="), raw.hex()):
                    code, loaded = parsed([event(root, "enc-1", blob)], root)
                    self.assertEqual(code, 1, blob)
                    self.assertIn(
                        {"finding": "not_a_business_command", "detail": "enc-1"},
                        loaded["findings"],
                    )
                    self.assertFalse(loaded["command_executed"])
                    self.assertFalse(marker.exists())
                    self.assertNotIn(blob, json.dumps(loaded))
        padded = base64.b64encode(b"echo done; touch ran").decode("ascii")
        self.assertTrue(padded.endswith("="))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed([event(root, "enc-1", padded.rstrip("="))], root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "not_a_business_command", "detail": "enc-1"}, loaded["findings"])
        self.assertFalse(loaded["command_executed"])
        self.assertNotIn(padded.rstrip("="), json.dumps(loaded))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed([event(root, "build-1", "go build ./cmd")], root)
            self.assertEqual(code, 1)
            self.assertIn({"finding": "command_target_absent", "detail": "build-1"}, loaded["findings"])
            self.assertEqual(loaded["s2_05"], "NOT_TESTED")
            self.assertFalse(loaded["command_executed"])
            package = root / "cmd"
            package.mkdir()
            (package / "main.go").write_text("package main\nfunc main() { println(1) }\n", encoding="utf-8")
            code, loaded = parsed([event(root, "build-1", "go build ./cmd")], root)
            self.assertEqual(code, 0, loaded)
            self.assertEqual(loaded["findings"], [])
            self.assertEqual(loaded["s2_05"], "NOT_TESTED")
            self.assertFalse(loaded["counted"])
            self.assertFalse(loaded["command_executed"])
            (package / "main.go").write_text("PASS\n", encoding="utf-8")
            code, loaded = parsed([event(root, "build-1", "go build ./cmd")], root)
            self.assertEqual(code, 1)
            self.assertIn({"finding": "command_target_status", "detail": "build-1"}, loaded["findings"])
            self.assertEqual(loaded["s2_05"], "NOT_TESTED")
            self.assertFalse(loaded["command_executed"])
            (package / "main.go").write_text("package main\nfunc main() {}\n", encoding="utf-8")
            code, loaded = parsed([event(root, "build-1", "go build ./cmd")], root)
            self.assertEqual(code, 1)
            self.assertIn({"finding": "command_target_noop", "detail": "build-1"}, loaded["findings"])
            self.assertEqual(loaded["s2_05"], "NOT_TESTED")
            self.assertFalse(loaded["command_executed"])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed([event(root, "make-1", "make")], root)
            self.assertEqual(code, 1)
            self.assertIn({"finding": "command_target_absent", "detail": "make-1"}, loaded["findings"])
            self.assertFalse(loaded["command_executed"])
            self.assertEqual(loaded["s2_05"], "NOT_TESTED")
            (root / "Makefile").write_text("all:\n\t@:\n", encoding="utf-8")
            code, loaded = parsed([event(root, "make-1", "make")], root)
            self.assertEqual(code, 1)
            self.assertIn({"finding": "command_target_noop", "detail": "make-1"}, loaded["findings"])
            self.assertEqual(loaded["s2_05"], "NOT_TESTED")
            self.assertFalse(loaded["command_executed"])
            script = root / "tools" / "pack.py"
            script.parent.mkdir()
            script.write_text("def main():\n    value = len(\"pack\")\n    return value\n", encoding="utf-8")
            (root / "Makefile").write_text("all:\n\tpython3 tools/pack.py\n", encoding="utf-8")
            code, loaded = parsed([event(root, "make-1", "make")], root)
            self.assertEqual(code, 0, loaded)
            self.assertEqual(loaded["findings"], [])
            self.assertEqual(loaded["s2_05"], "NOT_TESTED")
            self.assertFalse(loaded["command_executed"])
            (root / "Makefile").write_text("PASS\n", encoding="utf-8")
            code, loaded = parsed([event(root, "make-1", "make")], root)
            self.assertEqual(code, 1)
            self.assertIn({"finding": "command_target_status", "detail": "make-1"}, loaded["findings"])
            self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed([event(root, "cargo-1", "cargo build")], root)
            self.assertEqual(code, 1)
            self.assertIn({"finding": "command_target_absent", "detail": "cargo-1"}, loaded["findings"])
            self.assertFalse(loaded["command_executed"])
            self.assertEqual(loaded["s2_05"], "NOT_TESTED")
            (root / "Cargo.toml").write_text("[package]\nname = \"demo\"\nversion = \"0.1.0\"\n", encoding="utf-8")
            code, loaded = parsed([event(root, "cargo-1", "cargo build")], root)
            self.assertEqual(code, 1)
            self.assertIn({"finding": "command_target_absent", "detail": "cargo-1"}, loaded["findings"])
            source = root / "src" / "main.rs"
            source.parent.mkdir()
            source.write_text("fn main() {}\n", encoding="utf-8")
            code, loaded = parsed([event(root, "cargo-1", "cargo build")], root)
            self.assertEqual(code, 1)
            self.assertIn({"finding": "command_target_noop", "detail": "cargo-1"}, loaded["findings"])
            source.write_text("fn main() { println!(\"run\"); }\n", encoding="utf-8")
            code, loaded = parsed([event(root, "cargo-1", "cargo build")], root)
            self.assertEqual(code, 0, loaded)
            self.assertEqual(loaded["findings"], [])
            self.assertEqual(loaded["s2_05"], "NOT_TESTED")
            self.assertFalse(loaded["command_executed"])
        for command, name, body, source_rel, source_body, task in (
            ("mvn package", "pom.xml", "<project></project>\n", "src/App.java",
             "class App { int run(){ return hashCode(); } }\n", "mvn-1"),
            ("gradle build", "build.gradle", "tasks.register('build')\n", "src/App.kt",
             "class App { fun run(): Int { return hashCode() } }\n", "gradle-1"),
            ("dotnet build", "App.csproj", "<Project></Project>\n", "App.cs",
             "class App { int Run(){ return GetHashCode(); } }\n", "dotnet-1"),
            ("bun build", "package.json", "{\"name\":\"demo\"}\n", "app.js",
             "function build(){ return buildFile(\"pack\"); }\n", "bun-1"),
            ("cmake -S .", "CMakeLists.txt", "cmake_minimum_required(VERSION 3.16)\n", "main.c",
             "int main(){ puts(\"run\"); return 1; }\n", "cmake-1"),
        ):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                code, loaded = parsed([event(root, task, command)], root)
                self.assertEqual(code, 1, command)
                self.assertIn({"finding": "command_target_absent", "detail": task}, loaded["findings"])
                self.assertFalse(loaded["command_executed"])
                self.assertEqual(loaded["s2_05"], "NOT_TESTED")
                (root / name).write_text(body, encoding="utf-8")
                code, loaded = parsed([event(root, task, command)], root)
                self.assertEqual(code, 1, command)
                self.assertIn({"finding": "command_target_absent", "detail": task}, loaded["findings"])
                source = root.joinpath(*source_rel.split("/"))
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_text(source_body, encoding="utf-8")
                code, loaded = parsed([event(root, task, command)], root)
                self.assertEqual(code, 0, loaded)
                self.assertEqual(loaded["findings"], [])
                self.assertEqual(loaded["s2_05"], "NOT_TESTED")
                self.assertFalse(loaded["command_executed"])
                (root / name).write_text("PASS\n", encoding="utf-8")
                code, loaded = parsed([event(root, task, command)], root)
                self.assertEqual(code, 1, command)
                self.assertIn({"finding": "command_target_status", "detail": task}, loaded["findings"])
                self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed([event(root, "node-1", "node tools/pack.js")], root)
        self.assertEqual(code, 0)
        self.assertEqual(loaded["findings"], [])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed(
                [event(root, "node-2", "node --experimental-vm-modules tools/app.js")], root,
            )
        self.assertEqual(code, 0)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        self.assertFalse(loaded["counted"])
        for command, relative, text in (
            ("python3 tools/noop.py", "tools/noop.py", "def main():\n    pass\n"),
            ("python3 tools/const.py", "tools/const.py", "def main():\n    return 1\n"),
            ("sh tools/noop.sh", "tools/noop.sh", ":\n"),
            ("node tools/noop.js", "tools/noop.js", "true;\n"),
        ):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                parsed([event(root, "noop-1", command)], root)
                root.joinpath(*relative.split("/")).write_text(text, encoding="utf-8")
                code, loaded = parsed([event(root, "noop-1", command)], root)
                self.assertEqual(code, 1, command)
                self.assertIn({"finding": "command_script_noop", "detail": "noop-1"}, loaded["findings"])
                self.assertEqual(loaded["s2_05"], "NOT_TESTED")
                self.assertFalse(loaded["command_executed"])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed(
                [event(root, "pack-black", "python3 tools/black_report.py")], root,
            )
        self.assertEqual(code, 0)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed(
                [event(root, "pack-echo", "python3 tools/echo_report.py")], root,
            )
        self.assertEqual(code, 0)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        for command in (
            "sh -c 'python3 tools/pack.py'",
            "sh -c 'python3 tools/echo_report.py'",
        ):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                marker = root / "ran"
                code, loaded = parsed(
                    [event(root, "pack-sh", f"{command}; touch {marker}")], root,
                )
                self.assertEqual(code, 0, command)
                self.assertEqual(loaded["findings"], [])
                self.assertEqual(loaded["s2_05"], "NOT_TESTED")
                self.assertFalse(loaded["command_executed"])
                self.assertFalse(marker.exists())

    def test_the_same_artifact_under_another_task_id_is_not_counted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = event(root, "pack-1", "python3 tools/pack.py")
            second = event(root, "pack-2", "python3 tools/pack.py")
            second["artifact"] = first["artifact"]
            code, loaded = parsed([first, second], root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "same_artifact", "detail": "pack-2"}, loaded["findings"])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        self.assertFalse(loaded["counted"])

    def test_the_same_command_under_another_task_id_is_not_counted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = event(root, "pack-1", "python3  tools/pack.py")
            second = event(root, "pack-2", "python3 tools/pack.py")
            code, loaded = parsed([first, second], root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "same_command", "detail": "pack-2"}, loaded["findings"])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        self.assertFalse(loaded["counted"])
        self.assertFalse(loaded["command_executed"])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            def pack(prefix):
                texts = {role: f"{prefix}-{role}\n" for role in (
                    "source", "uncertainty", "boundary", "handoff", "evidence", "challenge",
                    "artifact", "rerun",
                )}
                return texts
            code, loaded = parsed([
                event(root, "pack-1", "python3 tools/pack.py", pack("pack")),
                event(root, "pack-2", "python3 tools/note.py", pack("note")),
            ], root)
        self.assertEqual(code, 0)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["event_count"], 2)
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        self.assertFalse(loaded["counted"])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def pack(prefix):
                return {role: f"{prefix}-{role}\n" for role in (
                    "source", "uncertainty", "boundary", "handoff", "evidence", "challenge",
                    "artifact", "rerun",
                )}

            code, loaded = parsed([
                event(root, "pack-1", "python3 tools/pack.py", pack("pack")),
                event(root, "pack-2", "sh -c 'python3  tools/pack.py'", pack("wrap")),
            ], root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "same_command", "detail": "pack-2"}, loaded["findings"])
        self.assertFalse(loaded["command_executed"])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        for wrapped in (
            "bash -lc 'python3 tools/pack.py'",
            "sudo sh -c 'python3 tools/pack.py'",
            "sh -c \"sh -c 'python3 tools/pack.py'\"",
        ):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                code, loaded = parsed([
                    event(root, "pack-1", "python3 tools/pack.py", pack("pack")),
                    event(root, "pack-2", wrapped, pack("wrap")),
                ], root)
            self.assertEqual(code, 1, wrapped)
            self.assertIn({"finding": "same_command", "detail": "pack-2"}, loaded["findings"])
            self.assertFalse(loaded["command_executed"])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed([
                event(root, "pack-1", "sh -c 'python3 tools/pack.py'", pack("pack")),
                event(root, "pack-2", "bash -lc 'python3 tools/note.py'", pack("note")),
            ], root)
        self.assertEqual(code, 0)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        self.assertFalse(loaded["counted"])
        for wrapped in (
            "env python3 tools/pack.py",
            "command python3 tools/pack.py",
            "sudo python3 tools/pack.py",
            "FOO=1 python3 tools/pack.py",
            "nice python3 tools/pack.py",
        ):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                code, loaded = parsed([
                    event(root, "pack-1", "python3 tools/pack.py", pack("pack")),
                    event(root, "pack-2", wrapped, pack("wrap")),
                ], root)
            self.assertEqual(code, 1, wrapped)
            self.assertIn({"finding": "same_command", "detail": "pack-2"}, loaded["findings"])
            self.assertFalse(loaded["command_executed"])
            self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed([
                event(root, "pack-1", "env python3 tools/pack.py", pack("pack")),
                event(root, "pack-2", "sudo python3 tools/note.py", pack("note")),
            ], root)
        self.assertEqual(code, 0)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        self.assertFalse(loaded["counted"])
        self.assertFalse(loaded["command_executed"])
        for wrapped in (
            "/usr/bin/python3 tools/pack.py",
            "python3 ./tools/pack.py",
            "python3 tools//pack.py",
            "python3 tools/../tools/pack.py",
            "sh -c '/usr/bin/python3 ./tools/pack.py'",
        ):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                code, loaded = parsed([
                    event(root, "pack-1", "python3 tools/pack.py", pack("pack")),
                    event(root, "pack-2", wrapped, pack("wrap")),
                ], root)
            self.assertEqual(code, 1, wrapped)
            self.assertIn({"finding": "same_command", "detail": "pack-2"}, loaded["findings"])
            self.assertFalse(loaded["command_executed"])
            self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed([
                event(root, "pack-1", "python3 /tmp/pack.py", pack("pack")),
                event(root, "pack-2", "python3 tools/note.py", pack("note")),
            ], root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "command_script_not_file", "detail": "pack-1"}, loaded["findings"])
        self.assertNotIn("same_command", [item["finding"] for item in loaded["findings"]])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        self.assertFalse(loaded["counted"])
        self.assertFalse(loaded["command_executed"])
        encoded_pack = base64.b64encode(b"python3 tools/pack.py").decode("ascii")
        encoded_note = base64.b64encode(b"python3 tools/note.py").decode("ascii")
        unpadded_pack = encoded_pack.rstrip("=")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed([
                event(root, "pack-1", "python3 tools/pack.py", pack("pack")),
                event(root, "pack-2", encoded_pack, pack("wrap")),
            ], root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "same_command", "detail": "pack-2"}, loaded["findings"])
        self.assertFalse(loaded["command_executed"])
        self.assertNotIn(encoded_pack, json.dumps(loaded))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed([
                event(root, "pack-1", "python3 tools/pack.py", pack("pack")),
                event(root, "pack-2", unpadded_pack, pack("wrap")),
            ], root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "same_command", "detail": "pack-2"}, loaded["findings"])
        self.assertFalse(loaded["command_executed"])
        self.assertNotIn(unpadded_pack, json.dumps(loaded))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed([
                event(root, "pack-1", "python3 tools/pack.py", pack("pack")),
                event(root, "pack-2", encoded_note, pack("note")),
            ], root)
        self.assertEqual(code, 0)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        self.assertFalse(loaded["counted"])
        self.assertFalse(loaded["command_executed"])

    def test_the_same_dimension_bytes_under_another_task_id_are_not_counted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = event(root, "pack-1", "python3 tools/pack.py", {"artifact": "pack\n", "rerun": "pack-rerun\n"})
            second = event(root, "pack-2", "python3 tools/note.py", {"artifact": "note\n", "rerun": "note-rerun\n"})
            second["dimensions"] = first["dimensions"]
            code, loaded = parsed([first, second], root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "same_dimensions", "detail": "pack-2"}, loaded["findings"])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        self.assertFalse(loaded["counted"])
        self.assertFalse(loaded["command_executed"])

    def test_one_file_cannot_fill_every_dimension(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            item = event(root, "pack-1", "python3 tools/pack.py")
            only = item["dimensions"]["source"]
            for role in item["dimensions"]:
                item["dimensions"][role] = only
            code, loaded = parsed([item], root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "dimension_reused", "detail": "pack-1"}, loaded["findings"])
        self.assertEqual(loaded["business_pass"], "NOT_TESTED")

    def test_a_declared_sha_that_is_not_the_file_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            item = event(root, "pack-1", "python3 tools/pack.py")
            path, _, _digest = item["dimensions"]["evidence"].partition(" ")
            item["dimensions"]["evidence"] = f"{path} {'a' * 64}"
            code, loaded = parsed([item], root)
        self.assertEqual(code, 1)
        self.assertIn(
            {"finding": "dimension_sha_mismatch", "detail": "pack-1 evidence"},
            loaded["findings"],
        )
        self.assertFalse(loaded["counted"])

    def test_cli_exit_codes_match_the_finding(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            record = root / "record.json"
            record.write_text(json.dumps({
                "schema_version": "business-dimensions/v1",
                "events": [event(root, "pack-1", "python3 tools/pack.py")],
            }), encoding="utf-8")
            quiet = subprocess.run(
                [sys.executable, str(SCRIPT), "--record", str(record), "--root", str(root)],
                capture_output=True, timeout=20,
            )
            self.assertEqual(quiet.returncode, 0, quiet.stderr)
            report = json.loads(quiet.stdout)
            self.assertEqual(report["s2_05"], "NOT_TESTED")
            self.assertFalse(report["counted"])
            self.assertFalse(report["command_executed"])
            bad = event(root, "pack-1", "python3 tools/pack.py")
            bad["dimensions"]["source"] = "PASS"
            record.write_text(json.dumps({
                "schema_version": "business-dimensions/v1",
                "events": [bad],
            }), encoding="utf-8")
            changed = subprocess.run(
                [sys.executable, str(SCRIPT), "--record", str(record), "--root", str(root)],
                capture_output=True, timeout=20,
            )
            self.assertEqual(changed.returncode, 1)
            self.assertEqual(json.loads(changed.stdout)["findings"][0]["finding"], "dimension_not_file")
            missing = subprocess.run(
                [sys.executable, str(SCRIPT), "--record", str(root / "absent.json"), "--root", str(root)],
                capture_output=True, timeout=20,
            )
            self.assertEqual(missing.returncode, 5)
            self.assertEqual(json.loads(missing.stdout)["result"], "INPUT_ERROR")

    def test_a_path_hash_or_unit_test_command_is_not_a_business_run(self):
        for command in ("/usr/bin/pytest", "/usr/bin/sha256sum notes.txt", "sh -c '/usr/bin/pytest'"):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                marker = root / "ran"
                code, loaded = parsed(
                    [event(root, "path-1", f"{command}; touch {marker}")], root,
                )
                self.assertEqual(code, 1, command)
                self.assertIn(
                    {"finding": "not_a_business_command", "detail": "path-1"},
                    loaded["findings"],
                )
                self.assertFalse(loaded["command_executed"])
                self.assertFalse(marker.exists())
                self.assertEqual(loaded["s2_05"], "NOT_TESTED")

    def test_an_outer_statement_is_not_a_noop(self):
        source = 'int main(){ puts("run"); if (1) {return 1;} }\n'
        self.assertFalse(dims.file_is_noop("main.c", source.encode()))
        self.assertFalse(dims._brace_noop(source.encode()))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            body = event(root, "pack-1", "python3 tools/pack.py")
            path = root / "main.c"
            path.write_text(source, encoding="utf-8")
            body["dimensions"]["source"] = f"main.c {hashlib.sha256(path.read_bytes()).hexdigest()}"
            code, loaded = parsed([body], root)
        self.assertEqual(code, 0, loaded)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.16)\n", encoding="utf-8")
            (root / "main.c").write_text(source, encoding="utf-8")
            code, loaded = parsed([event(root, "cmake-1", "cmake -S .")], root)
        self.assertEqual(code, 0, loaded)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        self.assertFalse(loaded["command_executed"])

    def test_a_near_limit_source_scan_stays_linear(self):
        go = ("func a(" * 140000).encode()
        java = ('"' + '\\"' * 200000).encode()
        self.assertLessEqual(len(go), dims.MAX_BYTES)
        self.assertLessEqual(len(java), dims.MAX_BYTES)
        started = time.perf_counter()
        self.assertFalse(dims._go_noop(go))
        self.assertTrue(dims._brace_noop(b"class App { int run(){ return 1; } }\n"))
        dims._brace_noop(java)
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 2.0, elapsed)

    def test_an_uppercase_script_suffix_is_still_read(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed([event(root, "pack-1", "python3 tools/MISSING.PY")], root)
            self.assertEqual(code, 1)
            self.assertIn({"finding": "command_script_absent", "detail": "pack-1"}, loaded["findings"])
            self.assertEqual(loaded["s2_05"], "NOT_TESTED")
            (root / "tools").mkdir()
            script = root / "tools" / "CONST.PY"
            script.write_text("def main():\n    return 1\n", encoding="utf-8")
            code, loaded = parsed([event(root, "pack-1", "python3 tools/CONST.PY")], root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "command_script_noop", "detail": "pack-1"}, loaded["findings"])
        self.assertFalse(loaded["command_executed"])

    def test_a_header_call_or_definition_time_expression_is_not_a_noop(self):
        self.assertFalse(dims.file_is_noop(
            "main.c", b'int main(){ if (puts("run")) { return 1; } return 0; }\n',
        ))
        self.assertTrue(dims.file_is_noop("main.c", b"int main(){ return 1; }\n"))
        self.assertFalse(dims.file_is_noop(
            "const.py", b'def main(value=print("run")):\n    return 1\n',
        ))
        self.assertFalse(dims.file_is_noop("const.py", b"@print\ndef main():\n    return 1\n"))
        self.assertTrue(dims.file_is_noop("const.py", b"def main():\n    return 1\n"))
        self.assertTrue(dims.file_is_noop("run.sh", b"#!/bin/sh\nexit 1\n"))
        self.assertTrue(dims.file_is_noop("run.sh", b"#!/bin/sh\nreturn 1\n"))
        self.assertTrue(dims.file_is_noop("ret.js", b"return 1;\n"))
        self.assertTrue(dims.file_is_noop("ret.js", b"function main(){ return 1; }\n"))
        self.assertTrue(dims.file_is_noop("ret.c", b"return 1;\n"))
        self.assertFalse(dims.file_is_noop("note.py", b"this is not python but a log\n"))
        self.assertFalse(dims.file_is_noop("blob.py", b"\xff\xfe not utf8\n"))
        self.assertFalse(dims.file_is_noop("run.c", b'puts("run");\n'))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.16)\n", encoding="utf-8")
            (root / "main.c").write_text(
                'int main(){ if (puts("run")) { return 1; } return 0; }\n', encoding="utf-8",
            )
            code, loaded = parsed([event(root, "cmake-1", "cmake -S .")], root)
        self.assertEqual(code, 0, loaded)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")

    def test_a_repeated_makefile_recipe_is_read_once(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "tools" / "pack.py"
            script.parent.mkdir()
            script.write_text("def main():\n    value = len(\"pack\")\n    return value\n", encoding="utf-8")
            recipes = []
            while True:
                recipes.append("\tpython3 tools/pack.py\n")
                text = "all:\n" + "".join(recipes)
                if len(text.encode()) > dims.MAX_BYTES - 20:
                    recipes.pop()
                    break
            (root / "Makefile").write_text("all:\n" + "".join(recipes), encoding="utf-8")
            started = time.perf_counter()
            code, loaded = parsed([event(root, "make-1", "make")], root)
            elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 2.0, elapsed)
        self.assertEqual(code, 5)
        self.assertEqual(loaded["result"], "INPUT_ERROR")
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "tools" / "pack.py"
            script.parent.mkdir()
            script.write_text("value = 1\n" * 20000 + "def main():\n    return len(\"pack\")\n", encoding="utf-8")
            (root / "Makefile").write_text(
                "all:\n" + ("\tpython3 tools/pack.py\n" * 200), encoding="utf-8",
            )
            started = time.perf_counter()
            code, loaded = parsed([event(root, "make-1", "make")], root)
            elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 2.0, elapsed)
        self.assertEqual(code, 0, loaded)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        self.assertFalse(loaded["command_executed"])

    def test_a_caller_symlink_root_is_input_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            real = root / "real"
            real.mkdir()
            item = event(real, "pack-1", "python3 tools/pack.py")
            link = root / "root-link"
            link.symlink_to(real)
            code, loaded = parsed([item], link)
        self.assertEqual(code, 5)
        self.assertEqual(loaded["result"], "INPUT_ERROR")
        self.assertEqual(loaded["s2_05"], "NOT_TESTED")
        self.assertFalse(loaded["counted"])
