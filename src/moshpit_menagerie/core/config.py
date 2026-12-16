"""User configuration stored as TOML.

The file lives at ``$XDG_CONFIG_HOME/moshpit-menagerie/config.toml`` (default
``~/.config/moshpit-menagerie/config.toml``).  Both the CLI (``config get/set``)
and the GUI settings page read and write this one file.

Keys
----
ffglitch_dir : str
    Directory containing ``ffgac``, ``ffedit`` and ``fflive``.
gpu_backend : str
    One of ``auto``, ``cuda``, ``vaapi``, ``qsv``, ``cpu``.
gpu_device : str
    Pinned device: an NVIDIA index (``0``) or a render node (``/dev/dri/renderD129``).
    Empty means "let the backend choose".
cache_dir : str
    Overrides ``$XDG_CACHE_HOME/moshpit-menagerie``.  Empty means the default.
theme : str
    GUI theme (only ``calm`` exists today; see ``gui/theme.py`` to add one).
reduce_motion : str
    ``true`` or ``false``: turn off GUI animation (busy bars, looping previews).
cache_policy : str
    What to do with the cache when the GUI closes: ``ask`` (show a prompt), ``clear``
    (always empty it), ``prune`` (trim it to the limits below, least recently used first)
    or ``keep`` (leave it alone).
cache_max_gb : str
    Size limit in GB for ``prune`` (a positive number).
cache_max_age_days : str
    Age limit in days for ``prune``; ``0`` means no age limit.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import asdict, dataclass, fields
from pathlib import Path

APP_NAME = "moshpit-menagerie"
ENV_PREFIX = "MOSHPIT_MENAGERIE_"
GPU_BACKENDS = ("auto", "cuda", "vaapi", "qsv", "cpu")
THEMES = ("calm",)  # keep in step with gui.theme.PALETTES
CACHE_POLICIES = ("ask", "clear", "prune", "keep")


class ConfigError(ValueError):
    """Raised for unknown keys or invalid values; the message says how to fix it."""


@dataclass(frozen=True)
class Config:
    """All user-settable options.  Empty string means "unset"."""

    ffglitch_dir: str = ""
    gpu_backend: str = "auto"
    gpu_device: str = ""
    cache_dir: str = ""
    theme: str = "calm"
    reduce_motion: str = "false"
    cache_policy: str = "ask"
    cache_max_gb: str = "5"
    cache_max_age_days: str = "0"


def config_keys() -> tuple[str, ...]:
    """Return the names of all settable keys."""
    return tuple(f.name for f in fields(Config))


def config_path() -> Path:
    """Return the path of the config file (which may not exist yet)."""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / APP_NAME / "config.toml"


def default_cache_dir() -> Path:
    """Return the cache directory, honouring ``cache_dir`` in the config."""
    configured = load_config().cache_dir
    if configured:
        return Path(configured).expanduser()
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / APP_NAME


def load_config(path: Path | None = None) -> Config:
    """Load the config file; a missing file yields the defaults.

    Raises
    ------
    ConfigError
        If the file exists but is not valid TOML.
    """
    path = path or config_path()
    if not path.is_file():
        return Config()
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(
            f"{path} is not valid TOML ({exc}). Fix or delete the file, "
            f"or re-create it with `{APP_NAME} config set KEY VALUE`."
        ) from exc
    known = {k: str(v) for k, v in raw.items() if k in config_keys()}
    return Config(**known)


def save_config(cfg: Config, path: Path | None = None) -> Path:
    """Write ``cfg`` to disk (creating the directory) and return the path."""
    path = path or config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{key} = {_toml_string(value)}" for key, value in asdict(cfg).items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def check_key(key: str) -> None:
    """Raise :class:`ConfigError` for an unknown key."""
    if key not in config_keys():
        raise ConfigError(f"Unknown config key {key!r}. Valid keys: {', '.join(config_keys())}.")


def validate(key: str, value: str) -> str:
    """Check a key/value pair and return the normalised value."""
    check_key(key)
    if key == "gpu_backend" and value not in GPU_BACKENDS:
        raise ConfigError(f"gpu_backend must be one of: {', '.join(GPU_BACKENDS)} (got {value!r}).")
    if key == "theme" and value not in THEMES:
        raise ConfigError(f"theme must be one of: {', '.join(THEMES)} (got {value!r}).")
    if key == "reduce_motion":
        value = value.lower()
        if value not in ("true", "false"):
            raise ConfigError(f"reduce_motion must be true or false (got {value!r}).")
    if key == "cache_policy" and value not in CACHE_POLICIES:
        raise ConfigError(
            f"cache_policy must be one of: {', '.join(CACHE_POLICIES)} (got {value!r})."
        )
    if key == "cache_max_gb":
        value = _number(key, value, minimum=0.0, allow_zero=False)
    if key == "cache_max_age_days":
        value = _number(key, value, minimum=0.0, allow_zero=True)
    if key in ("ffglitch_dir", "cache_dir") and value:
        value = str(Path(value).expanduser())
    return value


def _number(key: str, value: str, *, minimum: float, allow_zero: bool) -> str:
    """Validate a non-negative number (positive unless ``allow_zero``) and return it as text."""
    try:
        number = float(value)
    except ValueError:
        raise ConfigError(f"{key} must be a number (got {value!r}).") from None
    if number < minimum or (number == minimum and not allow_zero):
        what = "zero or more" if allow_zero else "greater than zero"
        raise ConfigError(f"{key} must be {what} (got {value!r}).")
    return f"{number:g}"


def set_value(key: str, value: str, path: Path | None = None) -> Config:
    """Set one key in the config file and return the new config."""
    value = validate(key, value)
    current = asdict(load_config(path))
    current[key] = value
    cfg = Config(**current)
    save_config(cfg, path)
    return cfg


def get_value(key: str, path: Path | None = None) -> str:
    """Return one key from the config file."""
    check_key(key)
    return str(asdict(load_config(path))[key])


def _toml_string(value: str) -> str:
    """Quote ``value`` as a TOML basic string."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'
