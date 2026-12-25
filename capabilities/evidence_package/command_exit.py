#!/usr/bin/env python3
"""Reject a recorded exit code that belongs to tee, not the original command.

A pipeline into tee returns tee's status unless the shell really had
pipefail. The record's pipefail field is a claim, so it cannot clear the
substitution. A path such as ``| /usr/bin/tee``, ``|& tee``, and a leading
``command``, ``env``, or ``busybox`` in front of tee are the same
substitution. So is ``sh -c 'false | tee out'`` and the same script under
``bash``, ``dash``, ``env``, or ``busybox sh``. ``sudo tee``, ``xargs tee``,
``nice tee``, ``stdbuf -oL tee``, and ``nohup tee`` are the same substitution.
``env echo tee`` and ``sudo echo tee`` are not. Text inside quotes is not a
pipe, including a quoted ``| tee`` inside the ``-c`` script. A base64, hex,
percent-encoded, or HTML form of the whole command or of a ``-c`` script is
read as text and is not executed. This tool does
not execute the command and does not adopt the recorded code as the task
exit. business_pass stays NOT_TESTED.

Exit codes: 0 the command text is not a tee pipeline; 1 it is; 5 the record
cannot be read.
"""
import argparse
import base64
import html
import json
import re
import urllib.parse
import os
from pathlib import Path
import stat
import sys

MAX_BYTES = 1024 * 1024
MAX_JSON_DEPTH = 64
KEYS = {"schema_version", "command", "exit_code", "pipefail"}


class InputError(ValueError):
    """The record cannot be read. Exit 5."""


def read_regular(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        raise InputError(f"unreadable {path}: {error.strerror}") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise InputError(f"not a regular file: {path}")
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            raw = stream.read(MAX_BYTES + 1)
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) > MAX_BYTES:
        raise InputError(f"{path} exceeds size limit")
    return raw


def _pairs(seq):
    keys = [key for key, _ in seq]
    if len(keys) != len(set(keys)):
        raise InputError("duplicate key")
    return dict(seq)


def json_depth_exceeds(value, limit=MAX_JSON_DEPTH):
    stack = [(value, 1)]
    while stack:
        current, depth = stack.pop()
        if depth > limit:
            return True
        if isinstance(current, dict):
            for child in current.values():
                stack.append((child, depth + 1))
        elif isinstance(current, list):
            for child in current:
                stack.append((child, depth + 1))
    return False


def load_record(path):
    raw = read_regular(path)
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs)
    except RecursionError:
        raise InputError("JSON nested too deeply") from None
    except (UnicodeError, json.JSONDecodeError) as error:
        raise InputError(f"record is not JSON: {error}") from None
    if json_depth_exceeds(document):
        raise InputError("JSON nested too deeply")
    if not isinstance(document, dict) or set(document) != KEYS:
        raise InputError("record keys must be the command-exit/v1 set")
    if document["schema_version"] != "command-exit/v1":
        raise InputError("schema_version must be command-exit/v1")
    command = document["command"]
    code = document["exit_code"]
    pipefail = document["pipefail"]
    if not isinstance(command, str) or not command.strip() or len(command) > 4096:
        raise InputError("command must be a non-empty string")
    if type(code) is not int or not 0 <= code <= 255:
        raise InputError("exit_code must be an integer from 0 to 255")
    if type(pipefail) is not bool:
        raise InputError("pipefail must be boolean")
    return document


def _continued(text, index):
    """Unquoted or double-quoted backslash-newline is removed, not a word."""
    return (
        index + 1 < len(text)
        and text[index] == "\\"
        and text[index + 1] == "\n"
    )


def _comment_at(text, index):
    """An unquoted # starts a comment only at the beginning of a word."""
    if index >= len(text) or text[index] != "#":
        return False
    if index == 0:
        return True
    prev = text[index - 1]
    return prev.isspace() or prev in "|;<>&"


def _skip_comment(text, index):
    n = len(text)
    while index < n and text[index] != "\n":
        index += 1
    return index


def _word(text, start):
    """Return one shell word and the index after it. Quotes are not executed."""
    i = start
    n = len(text)
    out = []
    quote = None
    while i < n:
        ch = text[i]
        if quote == "'":
            if ch == "'":
                quote = None
            else:
                out.append(ch)
            i += 1
            continue
        if quote == '"':
            if _continued(text, i):
                i += 2
                continue
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                quote = None
                i += 1
                continue
            out.append(ch)
            i += 1
            continue
        if _continued(text, i):
            i += 2
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch.isspace() or ch in "|;<>&" or _comment_at(text, i):
            break
        if ch == "\\":
            if i + 1 < n:
                out.append(text[i + 1])
                i += 2
            else:
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out), i


def _basename(word):
    return word.rsplit("/", 1)[-1] if word else ""


def _assignment(word):
    name, sep, _value = word.partition("=")
    return bool(sep) and bool(name) and name.replace("_", "a").isalnum() and not name[0].isdigit()


SHELLS = {"sh", "bash", "dash", "ash", "ksh", "zsh"}
TAKES_ARG = {
    "sudo": {"-u", "-g", "-p", "-h", "-C", "-D", "-T", "-U", "-r", "-t"},
    "xargs": {"-n", "-I", "-L", "-P", "-s", "-a", "-E", "-d", "-J", "-R", "-e"},
    "nice": {"-n"},
    "stdbuf": {"-i", "-o", "-e"},
    "ionice": {"-c", "-n", "-p"},
    "time": {"-f", "-o"},
    "nohup": set(),
}


def _after_options(words, index, takes_arg):
    """Index of the command after flags. None when an option argument is missing."""
    while index < len(words):
        word = words[index]
        if word == "--":
            return index + 1
        if word.startswith("--"):
            index += 1
            continue
        if word.startswith("-") and word != "-":
            flags = word[1:]
            for offset, flag in enumerate(flags):
                if f"-{flag}" in takes_arg:
                    if flags[offset + 1:]:
                        return index + 1
                    return index + 2 if index + 1 < len(words) else None
            index += 1
            continue
        return index
    return index


def _split_env_s(text):
    """Split an env -S string on spaces. Quotes stay inside the checker."""
    words = []
    current = []
    quote = None
    index = 0
    while index < len(text):
        ch = text[index]
        if quote:
            if ch == quote:
                quote = None
            elif ch == "\\" and quote == '"' and index + 1 < len(text):
                current.append(text[index + 1])
                index += 2
                continue
            else:
                current.append(ch)
            index += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            index += 1
            continue
        if ch in " \t":
            if current:
                words.append("".join(current))
                current = []
            index += 1
            continue
        if ch == "#" and not current:
            break
        current.append(ch)
        index += 1
    if current:
        words.append("".join(current))
    return words


def _after_env(words, index):
    """Words of the utility env would run. None when an option is unknown."""
    index += 1
    pending = []
    while True:
        if pending:
            word = pending.pop(0)
        elif index < len(words):
            word = words[index]
            index += 1
        else:
            return None
        if _assignment(word) or word in {"-i", "-0", "-v"}:
            continue
        if word == "--":
            return pending + words[index:]
        if word in {"-u", "-C", "-P"} or (
            word.startswith("-S") and word != "-S" and not word.startswith("--")
        ):
            if word.startswith("-S"):
                pending = _split_env_s(word[2:]) + pending
                continue
            if pending:
                pending.pop(0)
            elif index < len(words):
                index += 1
            else:
                return None
            continue
        if word == "-S":
            if pending:
                spec = pending.pop(0)
            elif index < len(words):
                spec = words[index]
                index += 1
            else:
                return None
            pending = _split_env_s(spec) + pending
            continue
        if word.startswith("-"):
            return None
        return [word] + pending + words[index:]


def _command_is_tee(words):
    """The simple command runs tee, including a leading wrapper."""
    index = 0
    while index < len(words) and _assignment(words[index]):
        index += 1
    while index < len(words):
        base = _basename(words[index])
        if base == "tee":
            return True
        if base == "command":
            index += 1
            while index < len(words) and words[index].startswith("-"):
                index += 1
            continue
        if base == "env":
            rest = _after_env(words, index)
            if rest is None:
                return False
            words = rest
            index = 0
            continue
        if base == "busybox":
            index += 1
            continue
        if base in TAKES_ARG:
            index = _after_options(words, index + 1, TAKES_ARG[base])
            if index is None:
                return False
            continue
        return False
    return False


def _simple_words(text, start):
    """Words of one simple command. Redirections are not command words."""
    words = []
    i = start
    n = len(text)
    while i < n:
        while i < n and (text[i].isspace() or _continued(text, i)):
            i += 2 if _continued(text, i) else 1
        if i >= n or text[i] in "|;<&\n" or _comment_at(text, i):
            break
        if text[i] == ">":
            while i < n and text[i] in ">|":
                i += 1
            while i < n and text[i].isspace():
                i += 1
            _skipped, i = _word(text, i)
            continue
        word, nxt = _word(text, i)
        if word.isdigit() and nxt < n and text[nxt] in "<>":
            i = nxt
            while i < n and text[i] in "<>|":
                i += 1
            while i < n and text[i].isspace():
                i += 1
            _skipped, i = _word(text, i)
            continue
        if word:
            words.append(word)
        i = nxt
    return words


def _after_wrappers(words):
    """Words starting at the program after assignments, command, env, and busybox."""
    index = 0
    while index < len(words) and _assignment(words[index]):
        index += 1
    while index < len(words):
        base = _basename(words[index])
        if base == "command":
            index += 1
            while index < len(words) and words[index].startswith("-"):
                index += 1
            continue
        if base == "env":
            rest = _after_env(words, index)
            if rest is None:
                return None
            words = rest
            index = 0
            continue
        if base == "busybox":
            index += 1
            continue
        if base in TAKES_ARG:
            nxt = _after_options(words, index + 1, TAKES_ARG[base])
            if nxt is None:
                return None
            index = nxt
            continue
        return words[index:]
    return None


def _c_script(words):
    """The inline script when this simple command is ``shell -c script``."""
    words = _after_wrappers(words)
    if not words or _basename(words[0]) not in SHELLS:
        return None
    index = 1
    while index < len(words):
        word = words[index]
        if word == "--" or word.startswith("--"):
            return None
        if word.startswith("-") and word != "-":
            mark = word.rfind("c")
            if mark > 0 and (mark == 1 or word[1:mark].isalpha()):
                rest = word[mark + 1:]
                if rest:
                    return rest
                return words[index + 1] if index + 1 < len(words) else None
            if word[1:].isalpha():
                index += 1
                continue
        return None
    return None


def _simple_commands(command):
    """Word lists split on unquoted operators. Quoted text stays one word."""
    i = 0
    n = len(command)
    quote = None
    start = 0
    while i < n:
        ch = command[i]
        if quote:
            if ch == quote:
                quote = None
            elif ch == "\\" and quote == '"' and i + 1 < n:
                i += 1
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if _continued(command, i):
            i += 2
            continue
        if ch == "\\":
            i += 2
            continue
        if _comment_at(command, i):
            yield _simple_words(command, start)
            i = _skip_comment(command, i)
            start = i
            continue
        if ch in "|;<&\n":
            yield _simple_words(command, start)
            if ch == "|" and i + 1 < n and command[i + 1] in "|&":
                i += 2
            elif ch == "&" and i + 1 < n and command[i + 1] == "&":
                i += 2
            else:
                i += 1
            start = i
            continue
        i += 1
    yield _simple_words(command, start)


def _utf8(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return None
    if not text.strip():
        return None
    if any(not (ch.isprintable() or ch in "\n\t\r") for ch in text):
        return None
    return text


def _whole_decoded(text):
    """Encodings of the whole command. The text is not executed."""
    found = []

    def add(value):
        if isinstance(value, str) and value and value != text and value not in found:
            found.append(value)

    add(html.unescape(text))
    add(urllib.parse.unquote(urllib.parse.unquote(text)))
    stripped = text.strip()
    compact = "".join(stripped.split())
    body = compact.rstrip("=")
    if (
        re.fullmatch(r"[A-Za-z0-9+/_=\s-]+", stripped)
        and re.fullmatch(r"[A-Za-z0-9+/_-]+={0,2}", compact)
        and len(body) >= 8
        and len(compact) - len(body) <= 2
    ):
        standard = body.replace("-", "+").replace("_", "/")
        padded = standard + "=" * ((4 - len(standard) % 4) % 4)
        try:
            add(_utf8(base64.b64decode(padded, validate=True)))
        except (ValueError, TypeError):
            pass
    if (
        re.fullmatch(r"[0-9a-fA-F\s]+", stripped)
        and len(compact) >= 8
        and len(compact) % 2 == 0
    ):
        try:
            add(_utf8(bytes.fromhex(compact)))
        except ValueError:
            pass
    return found


def tee_pipeline(command, _seen=None):
    """True when an unquoted pipe's next command runs tee, including a path."""
    if _seen is None:
        _seen = set()
    if command in _seen:
        return False
    _seen.add(command)
    i = 0
    n = len(command)
    quote = None
    while i < n:
        ch = command[i]
        if quote:
            if ch == quote:
                quote = None
            elif ch == "\\" and quote == '"' and i + 1 < n:
                i += 1
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if _continued(command, i):
            i += 2
            continue
        if ch == "\\":
            i += 2
            continue
        if _comment_at(command, i):
            i = _skip_comment(command, i)
            continue
        if ch == "|" and i + 1 < n and command[i + 1] == "|":
            i += 2
            continue
        if ch == "|":
            j = i + 1
            if j < n and command[j] == "&":
                j += 1
            if _command_is_tee(_simple_words(command, j)):
                return True
        i += 1
    for words in _simple_commands(command):
        script = _c_script(words)
        if script is not None and tee_pipeline(script, _seen):
            return True
    for decoded in _whole_decoded(command):
        if tee_pipeline(decoded, _seen):
            return True
    return False


def assess(path):
    document = load_record(path)
    substituted = tee_pipeline(document["command"])
    report = {
        "schema_version": "command-exit-check/v2",
        "recorded_exit_code": document["exit_code"],
        "finding": "tee_exit_substituted" if substituted else None,
        "counts_as_task_exit": False,
        "original_exit_recomputed": "NOT_TESTED",
        "business_pass": "NOT_TESTED",
        "command_executed": False,
    }
    return (1 if substituted else 0), report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        code, report = assess(args.record)
    except InputError as error:
        report, code = {
            "schema_version": "command-exit-check/v2",
            "result": "INPUT_ERROR",
            "reason": str(error),
            "original_exit_recomputed": "NOT_TESTED",
            "business_pass": "NOT_TESTED",
            "command_executed": False,
        }, 5
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
