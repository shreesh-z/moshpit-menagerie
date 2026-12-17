"""Window layout and the recent-files lists, kept in ``$XDG_STATE_HOME/moshpit-menagerie/``.

Settings the user chose on purpose live in ``config.toml``; this file is for state the app
remembers on its own: where the window was, how the panels were split, which docks were open,
and the last clips and recipes.  It is plain JSON; a missing or damaged file is treated as
"nothing remembered" (a corrupt layout must never stop the app from starting).
"""

from __future__ import annotations

import base64
import json
import logging
import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import QByteArray

log = logging.getLogger("moshpit_menagerie.gui.ui_state")
APP_NAME = "moshpit-menagerie"
MAX_RECENT = 10


def state_path() -> Path:
    """``$XDG_STATE_HOME/moshpit-menagerie/ui_state.json`` (default ``~/.local/state``)."""
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / APP_NAME / "ui_state.json"


class UiState:
    """Loads the state file once and writes it back on every change."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or state_path()
        self.data: dict[str, Any] = self._read()

    def _read(self) -> dict[str, Any]:
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            log.warning("ignoring unreadable %s: %s", self.path, exc)
            return {}
        return loaded if isinstance(loaded, dict) else {}

    def save(self) -> None:
        """Write the file (best effort: failing to remember must not break the app)."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
        except OSError as exc:
            log.warning("could not save %s: %s", self.path, exc)

    # --------------------------------------------------------------- layout blobs

    def get_bytes(self, key: str) -> QByteArray | None:
        """A saved ``saveGeometry()`` / ``saveState()`` blob, or None."""
        text = self.data.get(key)
        if not isinstance(text, str):
            return None
        try:
            return QByteArray(base64.b64decode(text))
        except ValueError:
            return None

    def set_bytes(self, key: str, blob: QByteArray | bytes) -> None:
        raw = blob.data() if isinstance(blob, QByteArray) else blob
        self.data[key] = base64.b64encode(bytes(raw)).decode("ascii")

    def get_ints(self, key: str) -> list[int]:
        value = self.data.get(key)
        if isinstance(value, list) and all(isinstance(v, int) for v in value):
            return list(value)
        return []

    def set_ints(self, key: str, values: list[int]) -> None:
        self.data[key] = [int(v) for v in values]

    # --------------------------------------------------------------------- flags

    def flag(self, key: str) -> bool:
        """A remembered yes/no choice (False when never set)."""
        return self.data.get(key) is True

    def set_flag(self, key: str, value: bool) -> None:
        self.data[key] = bool(value)
        self.save()

    # ------------------------------------------------------------------- recents

    def recent(self, kind: str) -> list[Path]:
        """Recent ``"clips"`` or ``"recipes"`` that still exist, newest first."""
        names = self.data.get(f"recent_{kind}", [])
        paths = [Path(n) for n in names if isinstance(n, str)]
        return [p for p in paths if p.is_file()][:MAX_RECENT]

    def add_recent(self, kind: str, path: Path) -> None:
        """Put ``path`` first in the list (no duplicates, missing files pruned) and save."""
        path = path.expanduser().resolve()
        paths = [p for p in self.recent(kind) if p != path]
        self.data[f"recent_{kind}"] = [str(p) for p in [path, *paths][:MAX_RECENT]]
        self.save()

    def clear_recent(self, kind: str) -> None:
        self.data[f"recent_{kind}"] = []
        self.save()
