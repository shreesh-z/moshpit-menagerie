"""The render pipeline shared by the CLI and (later) the GUI.

``execute(recipe, output)`` = normalize -> split frames -> apply each step's mode
-> assemble + encode -> write ``<output>.recipe.toml``.
"""

from __future__ import annotations

import logging
import shlex
import shutil
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from moshpit_menagerie.bitstream.assemble import encode_m4v
from moshpit_menagerie.bitstream.m4v import Frame, read_stream, write_stream
from moshpit_menagerie.core import hw as hwmod
from moshpit_menagerie.core.cache import file_fingerprint, full_sha256
from moshpit_menagerie.core.normalize import NormalizedClip, normalize
from moshpit_menagerie.core.recipe import InputRef, Recipe, Step
from moshpit_menagerie.core.runner import ProgressCallback
from moshpit_menagerie.core.tools import find_tool
from moshpit_menagerie.modes.base import (
    FrameMode,
    Mode,
    ModeContext,
    ModeParams,
    ParamError,
    get_mode,
    param_specs,
)
from moshpit_menagerie.modes.transfer.base import TransferContext, TransferMode, WarpMode
from moshpit_menagerie.modes.vector.base import VectorMode
from moshpit_menagerie.mv.ffedit_io import BackendName, Job
from moshpit_menagerie.mv.ffedit_io import apply_steps as apply_steps_ffedit
from moshpit_menagerie.render.encode import choose_preset, software_preset

log = logging.getLogger("moshpit_menagerie.pipeline")


@dataclass(frozen=True)
class RenderResult:
    """Paths produced by :func:`execute`."""

    output: Path
    recipe: Path
    encoder: str


def tool_versions(ffglitch_dir: str | None = None) -> dict[str, str]:
    """Versions of the tools that influence the bitstream (recorded in recipes)."""
    versions = {}
    for name in ("ffmpeg", "ffgac"):
        tool = find_tool(name, ffglitch_dir)
        versions[name] = tool.version if tool else "missing"
    return versions


def make_recipe(
    input_path: Path,
    steps: list[Step],
    seed: int,
    *,
    codec: str = "h264",
    quality: int = 20,
    ffglitch_dir: str | None = None,
    known_hashes: dict[str, str] | None = None,
    meta: dict[str, Any] | None = None,
    fast_hash: bool = False,
) -> Recipe:
    """Validate ``steps`` and build a recipe, hashing the input and every file parameter.

    ``known_hashes`` (path -> sha256) avoids re-hashing files whose hash is already known,
    e.g. when mutating an existing recipe.  ``fast_hash`` uses the sampled fingerprint instead
    of a full sha256 (for previews, where hashing a 10 GB clip on every edit would be absurd).
    """
    known = known_hashes or {}

    def digest(path: Path) -> str:
        return known.get(str(path)) or (file_fingerprint(path) if fast_hash else full_sha256(path))

    inputs = [InputRef("input", str(input_path.resolve()), digest(input_path.resolve()))]
    checked: list[Step] = []
    for step in steps:
        parsed = get_mode(step.mode).Params.from_dict(step.params)
        checked.append(Step(step.mode, parsed.to_dict()))
        file_params = {spec.name for spec in param_specs(type(parsed)) if spec.is_file}
        for key, value in parsed.to_dict().items():
            if key in file_params and value:
                path = Path(value).expanduser().resolve()
                if path.is_file() and not any(i.path == str(path) for i in inputs):
                    inputs.append(InputRef(key, str(path), digest(path)))  # a missing file is
                    # reported by the mode when it runs
    return Recipe(
        seed=seed,
        steps=checked,
        inputs=inputs,
        codec=codec,
        quality=quality,
        tools=tool_versions(ffglitch_dir),
        meta=dict(meta or {}),
    )


def build_recipe(
    mode: str,
    input_path: Path,
    params: dict[str, Any],
    seed: int,
    *,
    codec: str = "h264",
    quality: int = 20,
    ffglitch_dir: str | None = None,
) -> Recipe:
    """Create a single-step recipe, validating ``params`` and hashing the inputs."""
    return make_recipe(input_path, [Step(mode, params)], seed, codec=codec, quality=quality,
                       ffglitch_dir=ffglitch_dir)  # fmt: skip


def stage_seed(seed: int, stage: int) -> int:
    """Seed for the ``stage``-th stage of a job: the job seed itself for the first stage."""
    if stage == 0:
        return seed
    return int(np.random.SeedSequence([seed, stage]).generate_state(1)[0])


def apply_steps(
    frames: list[Frame], steps: list[Step], seed: int, fps: float,
    load_clip: Callable[[str], list[Frame]],
) -> list[Frame]:  # fmt: skip
    """Apply bitstream-level steps in order with ONE seeded generator (deterministic)."""
    ctx = ModeContext(np.random.default_rng(seed), fps, load_clip)
    for step in steps:
        mode = get_mode(step.mode)
        if not isinstance(mode, FrameMode):
            raise TypeError(f"{step.mode!r} is a vector mode; it cannot run on bare frames.")
        frames = mode.apply(frames, mode.Params.from_dict(step.params), ctx)
    return frames


def step_kind(step: Step) -> str:
    """``frame`` (bitstream), ``vector`` (ffedit), ``transfer`` (two clips) or ``warp``."""
    mode = get_mode(step.mode)
    if isinstance(mode, WarpMode):
        return "warp"
    if isinstance(mode, TransferMode):
        return "transfer"
    return "vector" if isinstance(mode, VectorMode) else "frame"


def group_steps(steps: list[Step]) -> list[tuple[str, list[Step]]]:
    """Split steps into runs of the same kind: ``(kind, steps)``."""
    groups: list[tuple[str, list[Step]]] = []
    for step in steps:
        kind = step_kind(step)
        if groups and groups[-1][0] == kind:
            groups[-1][1].append(step)
        else:
            groups.append((kind, [step]))
    return groups


def _required_gop(steps: list[Step]) -> int | None:
    """First I-frame interval requested by any step (``None`` = single I-frame)."""
    for step in steps:
        mode: Mode = get_mode(step.mode)
        params: ModeParams = mode.Params.from_dict(step.params)
        gop = mode.gop(params)
        if gop is not None:
            return gop
    return None


def prepare(
    recipe: Recipe, input_path: Path | None, *, proxy: bool, ffglitch_dir: str | None,
    on_progress: ProgressCallback | None, cancel: threading.Event | None,
) -> tuple[NormalizedClip, list[Frame], bytes, Callable[[str], list[Frame]]]:  # fmt: skip
    """Normalize the input and return ``(clip, frames, header, load_clip)``."""
    source = input_path or Path(recipe.main_input().path)
    profile = hwmod.detect()
    gop = _required_gop(recipe.steps)
    clip = normalize(
        source, proxy=proxy, gop=gop, profile=profile, ffglitch_dir=ffglitch_dir,
        on_progress=on_progress, cancel=cancel,
    )  # fmt: skip
    stream = read_stream(clip.path)

    def load_clip(path: str) -> list[Frame]:
        other = normalize(
            Path(path).expanduser(), proxy=proxy, gop=gop, size=(clip.width, clip.height),
            profile=profile, ffglitch_dir=ffglitch_dir, on_progress=on_progress, cancel=cancel,
        )  # fmt: skip
        return read_stream(other.path).frames

    return clip, stream.frames, stream.header, load_clip


def execute(
    recipe: Recipe,
    output: Path,
    *,
    input_path: Path | None = None,
    proxy: bool = False,
    ffglitch_dir: str | None = None,
    keep_m4v: Path | None = None,
    mv_backend: BackendName = "auto",
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
) -> RenderResult:
    """Render ``recipe`` to ``output`` and write ``<output stem>.recipe.toml`` beside it.

    Consecutive steps of the same kind run together: bitstream steps on the frame list,
    vector and transfer steps through ffedit on intermediate ``.m4v`` files.  Each stage
    gets its own generator, seeded from the job seed (see :func:`stage_seed`).  A warp mode
    (``flow_warp``) renders the final video itself and must be the only step.
    """
    groups = group_steps(recipe.steps)
    job = Job(ffglitch_dir, on_progress, cancel)
    profile = hwmod.detect()
    ctx = TransferContext(job, profile, proxy, mv_backend, 25.0, recipe.seed, on_progress, cancel)
    if any(kind == "warp" for kind, _ in groups):
        used = _render_warp(recipe, groups, output, input_path, ctx)
    else:
        used = _render_m4v(recipe, groups, output, input_path, ctx, keep_m4v)
    recipe_path = output.with_name(output.stem + ".recipe.toml")
    recipe.save(recipe_path)
    return RenderResult(output, recipe_path, used)


def _render_warp(
    recipe: Recipe,
    groups: list[tuple[str, list[Step]]],
    output: Path,
    input_path: Path | None,
    ctx: TransferContext,
) -> str:
    if len(recipe.steps) != 1:
        raise ParamError("flow_warp renders the final video itself, so it must be the only step.")
    step = recipe.steps[0]
    mode = get_mode(step.mode)
    assert isinstance(mode, WarpMode)
    target = input_path or Path(recipe.main_input().path)
    return mode.render(target, output, mode.Params.from_dict(step.params), ctx,
                       recipe.codec, recipe.quality)  # fmt: skip


def _render_m4v(
    recipe: Recipe,
    groups: list[tuple[str, list[Step]]],
    output: Path,
    input_path: Path | None,
    ctx: TransferContext,
    keep_m4v: Path | None,
) -> str:
    clip, frames, header, load_clip = prepare(
        recipe, input_path, proxy=ctx.proxy, ffglitch_dir=ctx.job.ffglitch_dir,
        on_progress=ctx.on_progress, cancel=ctx.cancel,
    )  # fmt: skip
    fps = float(clip.fps)
    ctx.fps = fps
    with tempfile.TemporaryDirectory(prefix="moshpit-") as tmp:
        m4v = Path(tmp) / "stage0.m4v"
        write_stream(m4v, header, frames)
        for stage, (kind, steps) in enumerate(groups):
            seed = stage_seed(recipe.seed, stage)
            nxt = Path(tmp) / f"stage{stage + 1}.m4v"
            if kind == "vector":
                dicts = [{"mode": s.mode, "params": s.params} for s in steps]
                used = apply_steps_ffedit(m4v, nxt, dicts, seed, backend=ctx.backend, job=ctx.job)
                log.info("vector stage done with the %s backend", used)
            elif kind == "transfer":
                for i, step in enumerate(steps):
                    mode = get_mode(step.mode)
                    assert isinstance(mode, TransferMode)
                    out = nxt if i == len(steps) - 1 else Path(tmp) / f"stage{stage + 1}_{i}.m4v"
                    mode.apply_stream(m4v, out, mode.Params.from_dict(step.params), ctx)
                    m4v = out
                m4v = nxt
                continue
            else:
                current = read_stream(m4v)
                moshed = apply_steps(current.frames, steps, seed, fps, load_clip)
                write_stream(nxt, current.header, moshed)
            m4v = nxt
        if keep_m4v is not None:
            shutil.copyfile(m4v, keep_m4v)
        preset = choose_preset(ctx.profile, recipe.codec, recipe.quality)
        fallback = (
            software_preset(ctx.profile, recipe.codec, recipe.quality)
            if preset.is_hardware
            else None
        )
        used_preset = encode_m4v(
            m4v, output, clip.fps, preset, fallback=fallback,
            on_progress=ctx.on_progress, cancel=ctx.cancel,
        )  # fmt: skip
    return used_preset.name


def recipe_to_cli(
    recipe: Recipe,
    output: Path,
    recipe_path: Path | None = None,
    program: str = "moshpit-menagerie",
) -> str:
    """The shell command that reproduces ``recipe`` ("Copy as CLI command" in the GUI).

    A single plain step becomes ``run MODE IN -o OUT -p k=v ...`` (parameters equal to their
    defaults are left out).  Anything else (several steps, or generator metadata) needs the
    recipe file, so ``recipe_path`` is required and the command is ``recipe run``.
    """
    q = shlex.quote
    source = recipe.main_input().path
    extra = []
    if recipe.codec != "h264":
        extra += ["--codec", recipe.codec]
    if recipe.quality != 20:
        extra += ["--quality", str(recipe.quality)]
    if len(recipe.steps) != 1 or recipe.meta:
        if recipe_path is None:
            raise ParamError("This recipe has several steps: save it first, then copy the command.")
        return shlex.join([program, "recipe", "run", str(recipe_path), "-o", str(output)])
    step = recipe.steps[0]
    defaults = {s.name: s.default for s in param_specs(get_mode(step.mode).Params)}
    parts = [program, "run", step.mode, q(source), "-o", q(str(output)), "--seed", str(recipe.seed)]
    for key, value in step.params.items():
        if key == "regions":
            for start, end in value:
                parts += ["--region", f"{start:g}:{end:g}"]
        elif value != defaults.get(key):
            text = str(value).lower() if isinstance(value, bool) else str(value)
            parts += ["-p", q(f"{key}={text}")]
    return " ".join([*parts, *map(q, extra)])
