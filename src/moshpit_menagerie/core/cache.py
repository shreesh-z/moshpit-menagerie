"""Content-addressed cache under ``$XDG_CACHE_HOME/moshpit-menagerie``.

A cache key is ``sha256(input sample + size + mtime + params + tool versions)``.
"Input sample" is the first and last MiB of the file, so hashing a 10 GB clip
stays fast while edits still invalidate the key.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from moshpit_menagerie.core.config import Config, default_cache_dir

SAMPLE_BYTES = 1 << 20
GIB = 1 << 30
# The folders :func:`cache_path` writes into.  Clearing and pruning only ever touch these, so a
# ``cache_dir`` that points at a folder with other things in it cannot lose them.
KINDS = ("fields", "normalized", "previews", "thumbs")


def file_fingerprint(path: Path) -> str:
    """Fast sha256 over the head and tail of ``path`` plus its size and mtime."""
    stat = path.stat()
    digest = hashlib.sha256()
    digest.update(f"{stat.st_size}:{stat.st_mtime_ns}".encode())
    with path.open("rb") as handle:
        digest.update(handle.read(SAMPLE_BYTES))
        if stat.st_size > 2 * SAMPLE_BYTES:
            handle.seek(-SAMPLE_BYTES, 2)
            digest.update(handle.read(SAMPLE_BYTES))
    return digest.hexdigest()


def full_sha256(path: Path) -> str:
    """Full-content sha256 (used for the recipe, where exactness matters)."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def cache_key(input_path: Path, params: Mapping[str, Any], tool_versions: Mapping[str, str]) -> str:
    """Return a hex key for ``input_path`` processed with ``params`` by these tools."""
    payload = json.dumps(
        {"input": file_fingerprint(input_path), "params": params, "tools": tool_versions},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:32]


def cache_path(kind: str, key: str, suffix: str) -> Path:
    """Path for a cached artefact (the parent directory is created).

    An artefact that already exists is "used" now: its mtime is refreshed so that pruning
    removes the least recently *used* entries rather than the least recently created.
    """
    directory = default_cache_dir() / kind
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{key}{suffix}"
    if path.exists():
        os.utime(path)
    return path


def human_size(size: float) -> str:
    """``1536`` -> ``1.5 KB``."""
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def cache_files(root: Path | None = None) -> list[Path]:
    """Every cached file (only inside the known :data:`KINDS` folders of ``root``)."""
    root = root or default_cache_dir()
    return [f for kind in KINDS for f in (root / kind).rglob("*") if f.is_file()]


def cache_size(root: Path | None = None) -> int:
    """Total size of the cache in bytes."""
    return sum(f.stat().st_size for f in cache_files(root))


@dataclass(frozen=True)
class PruneResult:
    """What a clear or prune did."""

    removed: int  # files deleted
    freed: int  # bytes freed
    remaining: int  # bytes still in the cache


def clear_cache(root: Path | None = None) -> PruneResult:
    """Delete everything the cache holds."""
    root = root or default_cache_dir()
    files = cache_files(root)
    freed = sum(f.stat().st_size for f in files)
    for kind in KINDS:
        shutil.rmtree(root / kind, ignore_errors=True)
    return PruneResult(removed=len(files), freed=freed, remaining=0)


def prune(
    max_bytes: int | None = None, max_age_days: float | None = None, root: Path | None = None
) -> PruneResult:
    """Trim the cache: drop old entries first, then least recently used ones down to a size.

    Parameters
    ----------
    max_bytes : int, optional
        Keep the cache at or under this size.
    max_age_days : float, optional
        Delete anything not used for longer than this.  ``None`` or ``0`` disables it.
    """
    entries = sorted((f.stat().st_mtime, f.stat().st_size, f) for f in cache_files(root))
    removed = freed = 0
    remaining = sum(size for _m, size, _f in entries)
    cutoff = time.time() - max_age_days * 86400 if max_age_days else None
    for mtime, size, path in entries:  # oldest first
        too_old = cutoff is not None and mtime < cutoff
        too_big = max_bytes is not None and remaining > max_bytes
        if not (too_old or too_big):
            break  # sorted by age: nothing newer can be too old, and we are under the size
        try:
            path.unlink()
        except OSError:
            continue  # in use or already gone: skip it, the next run will try again
        removed, freed, remaining = removed + 1, freed + size, remaining - size
    return PruneResult(removed, freed, remaining)


def apply_policy(config: Config) -> PruneResult | None:
    """Carry out the non-interactive ``cache_policy``; ``None`` if the user must be asked.

    ``keep`` returns a result that removed nothing, so callers can treat "handled" uniformly.
    """
    if config.cache_policy == "ask":
        return None
    if config.cache_policy == "clear":
        return clear_cache()
    if config.cache_policy == "prune":
        age = float(config.cache_max_age_days)
        return prune(int(float(config.cache_max_gb) * GIB), age or None)
    return PruneResult(0, 0, cache_size())
