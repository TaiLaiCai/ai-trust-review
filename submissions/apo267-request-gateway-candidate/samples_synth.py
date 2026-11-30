"""Deterministic synthetic sample generator (APO-271, standard library only).

Generates EIGHT non-sensitive synthetic text samples (sample-1.txt .. sample-8.txt)
plus a manifest.json that fixes the inputs by full-length SHA-256:

  - per sample: byte length and full sha256 hex
  - batch digest: sha256 over the sorted "name sha256\\n" lines (full-length
    digests of every sample, one line each)

Nothing here reads private originals or hidden judges; the text is generated
from a fixed seed and is synthetic filler by construction. The same seed always
yields byte-identical samples, so any re-run on any machine sees the same
fixed inputs.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

SAMPLE_COUNT = 8
SEED_PREFIX = "apo271-synth-sample"
MANIFEST_NAME = "manifest.json"


def _digest_stream(seed: bytes):
    counter = 0
    while True:
        yield hashlib.sha256(seed + b"|" + str(counter).encode("ascii")).digest()
        counter += 1


def sample_bytes(index: int, target_length: int = 3072) -> bytes:
    """Deterministic synthetic filler text for sample number `index` (1-based)."""
    if not 1 <= index <= SAMPLE_COUNT:
        raise ValueError("sample index out of range: %r" % (index,))
    seed = ("%s-%d" % (SEED_PREFIX, index)).encode("ascii")
    lines: list = []
    size = 0
    for block in _digest_stream(seed):
        line = "SYNTH-%03d-%s" % (index, block.hex())
        chunk = (line + "\n").encode("utf-8")
        if size + len(chunk) > target_length:
            break
        lines.append(chunk)
        size += len(chunk)
    return b"".join(lines)


def batch_digest(sample_entries: list) -> str:
    """sha256 over sorted 'name sha256\\n' lines: the full-length batch digest."""
    joined = "".join(
        "%s %s\n" % (entry["name"], entry["sha256"])
        for entry in sorted(sample_entries, key=lambda e: e["name"])
    )
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def build_samples(out_dir: Path) -> dict:
    """Write the eight samples + manifest.json; return the manifest dict."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    entries = []
    for index in range(1, SAMPLE_COUNT + 1):
        data = sample_bytes(index)
        name = "sample-%d.txt" % index
        (out_dir / name).write_bytes(data)
        entries.append({
            "index": index,
            "name": name,
            "length_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        })
    manifest = {
        "candidate": "apo271-boundary-gateway-e2e",
        "samples": entries,
        "batch": {
            "algorithm": "sha256",
            "definition": "sha256 over sorted 'name sha256\\n' lines (full-length per-sample digests)",
            "batch_digest": batch_digest(entries),
        },
    }
    (out_dir / MANIFEST_NAME).write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def verify_samples(out_dir: Path, manifest: dict) -> None:
    """Fixed-input check: every sample must match its manifest full-length
    digest and the batch digest must match. Raises AssertionError on drift."""
    out_dir = Path(out_dir)
    for entry in manifest["samples"]:
        data = (out_dir / entry["name"]).read_bytes()
        assert len(data) == entry["length_bytes"], "length drift: %s" % entry["name"]
        assert hashlib.sha256(data).hexdigest() == entry["sha256"], \
            "sha256 drift: %s" % entry["name"]
    assert batch_digest(manifest["samples"]) == manifest["batch"]["batch_digest"], \
        "batch digest drift"


if __name__ == "__main__":
    import sys
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    built = build_samples(target)
    verify_samples(target, built)
    print(json.dumps({
        "samples": len(built["samples"]),
        "batch_digest": built["batch"]["batch_digest"],
        "dir": str(target.resolve()),
    }, indent=2))
