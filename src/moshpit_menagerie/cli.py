"""Command-line interface (typer).  A thin layer over the core API."""

from __future__ import annotations

import logging
import shutil
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from moshpit_menagerie import modes as _modes  # noqa: F401
from moshpit_menagerie.bitstream.m4v import M4vError
from moshpit_menagerie.core import cache as cache_mod
from moshpit_menagerie.core import config as cfg
from moshpit_menagerie.core import hw, pipeline, tools
from moshpit_menagerie.core.normalize import normalize as normalize_clip
from moshpit_menagerie.core.probe import probe
from moshpit_menagerie.core.recipe import Recipe, RecipeError
from moshpit_menagerie.core.runner import RunnerError
from moshpit_menagerie.modes import random as rnd
from moshpit_menagerie.modes.base import ParamError, all_modes, param_specs
from moshpit_menagerie.mv.extract import (
    extract_codec_field,
    extract_flow_field,
    render_overlay,
)
from moshpit_menagerie.mv.ffedit_io import Job
from moshpit_menagerie.mv.field import FieldError
from moshpit_menagerie.mv.flow import BACKENDS as FLOW_BACKENDS
from moshpit_menagerie.mv.store import save_field
from moshpit_menagerie.render.encode import CODECS, EncodeError

app = typer.Typer(help="moshpit-menagerie: a datamoshing toolkit.", no_args_is_help=True)
config_app = typer.Typer(help="Read and write config.toml.", no_args_is_help=True)
recipe_app = typer.Typer(help="Work with recipe.toml files.", no_args_is_help=True)
random_app = typer.Typer(
    help="Generate recipes at random (they never render; use `recipe run`).", no_args_is_help=True
)
cache_app = typer.Typer(help="Inspect and clean the cache.", no_args_is_help=True)
app.add_typer(config_app, name="config")
app.add_typer(cache_app, name="cache")
app.add_typer(recipe_app, name="recipe")
app.add_typer(random_app, name="random")

console = Console()

FFGLITCH_DIR_HELP = "Directory with ffgac/ffedit/fflive (overrides env var and config.toml)."
FfglitchDirOpt = Annotated[str | None, typer.Option("--ffglitch-dir", help=FFGLITCH_DIR_HELP)]


# ------------------------------------------------------------------------------ config


@config_app.command("get")
def config_get(
    key: Annotated[str | None, typer.Argument(help="Key; omit to list all.")] = None,
) -> None:
    """Print one config value, or every key when KEY is omitted."""
    try:
        if key is None:
            for name in cfg.config_keys():
                console.print(f"{name} = {cfg.get_value(name)!r}", highlight=False)
        else:
            console.print(cfg.get_value(key), highlight=False)
    except cfg.ConfigError as exc:
        _fail(str(exc))


@config_app.command("set")
def config_set(
    key: Annotated[str, typer.Argument(help=f"One of: {', '.join(cfg.config_keys())}.")],
    value: Annotated[str, typer.Argument(help="New value; use '' to clear.")],
) -> None:
    """Set a config value and save it to config.toml."""
    try:
        cfg.set_value(key, value)
    except cfg.ConfigError as exc:
        _fail(str(exc))
    console.print(f"Saved {key} to {cfg.config_path()}")


# ------------------------------------------------------------------------------ doctor


@dataclass(frozen=True)
class Check:
    """One row of the doctor table."""

    name: str
    ok: bool
    detail: str
    fix: str = ""


@cache_app.command("size")
def cache_size_cmd() -> None:
    """Show where the cache is, how big it is, and the cleanup policy."""
    config = cfg.load_config()
    console.print(f"Cache: {cfg.default_cache_dir()}", highlight=False)
    console.print(
        f"In use: {cache_mod.human_size(cache_mod.cache_size())} "
        f"({len(cache_mod.cache_files())} files)",
        highlight=False,
    )
    console.print(
        f"Policy: {config.cache_policy} (trim limit {config.cache_max_gb} GB, "
        f"age limit {config.cache_max_age_days} days; 0 = none)",
        highlight=False,
    )


@cache_app.command("clear")
def cache_clear_cmd(
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Do not ask first.")] = False,
) -> None:
    """Delete everything in the cache (renders and recipes are not touched)."""
    size = cache_mod.human_size(cache_mod.cache_size())
    if not yes and not typer.confirm(f"Delete {size} from {cfg.default_cache_dir()}?"):
        raise typer.Exit(1)
    result = cache_mod.clear_cache()
    console.print(f"Freed {cache_mod.human_size(result.freed)} ({result.removed} files).")


@cache_app.command("prune")
def cache_prune_cmd(
    max_gb: Annotated[
        float | None, typer.Option("--max-gb", help="Size limit (default: config).")
    ] = None,
    max_age_days: Annotated[
        float | None, typer.Option("--max-age-days", help="Age limit (default: config).")
    ] = None,
) -> None:
    """Trim the cache: old entries first, then least recently used down to the size limit."""
    config = cfg.load_config()
    limit = max_gb if max_gb is not None else float(config.cache_max_gb)
    age = max_age_days if max_age_days is not None else float(config.cache_max_age_days)
    result = cache_mod.prune(int(limit * cache_mod.GIB), age or None)
    console.print(
        f"Freed {cache_mod.human_size(result.freed)} ({result.removed} files); "
        f"{cache_mod.human_size(result.remaining)} left."
    )


@app.command()
def doctor(ffglitch_dir: FfglitchDirOpt = None) -> None:
    """Check tools, GPU support and optional libraries."""
    checks = tool_checks(ffglitch_dir)
    profile = hw.detect(ffmpeg=_ffmpeg_path(ffglitch_dir))
    checks += gpu_checks(profile) + python_gpu_checks()
    table = Table(title="moshpit-menagerie doctor", show_lines=False)
    for column in ("", "Check", "Detail", "How to fix"):
        table.add_column(column, overflow="fold")
    for check in checks:
        mark = "[green]✓[/green]" if check.ok else "[red]✗[/red]"
        table.add_row(mark, check.name, check.detail, "" if check.ok else check.fix)
    console.print(table)
    for note in profile.notes:
        console.print(f"[yellow]note:[/yellow] {note}")
    console.print(f"Config file: {cfg.config_path()}")
    console.print(f"Selected GPU backend: [bold]{profile.backend}[/bold]")


def tool_checks(ffglitch_dir: str | None) -> list[Check]:
    """One check per external tool, showing which source resolved it."""
    directory, source = tools.resolve_ffglitch_dir(ffglitch_dir)
    checks = []
    for name, tool in tools.find_all(ffglitch_dir).items():
        if tool is not None:
            checks.append(Check(name, True, f"{tool.path}  [{tool.source}]\n{tool.version}"))
        else:
            checks.append(
                Check(name, False, _missing_detail(name, directory, source), _tool_fix(name))
            )
    return checks


def gpu_checks(profile: hw.HwProfile) -> list[Check]:
    """Checks derived from the ffmpeg-based hardware profile."""
    nvenc = [e for e in hw.NVENC_ENCODERS if profile.has_encoder(e)]
    vaapi = [e for e in hw.VAAPI_ENCODERS if profile.has_encoder(e)]
    gpus = "\n".join(f"{d.ident}: {d.description}" for d in profile.devices)
    return [
        Check(
            "GPU devices",
            bool(profile.devices),
            gpus or "none found",
            "Install the NVIDIA driver (`nvidia`/`nvidia-open`) or check /dev/dri permissions.",
        ),
        Check("ffmpeg cuda hwaccel", "cuda" in profile.hwaccels, "NVDEC", _FFMPEG_HINT),
        Check("ffmpeg scale_cuda", profile.has_filter("scale_cuda"), "GPU scaling", _FFMPEG_HINT),
        Check("NVENC encoders", bool(nvenc), ", ".join(nvenc), _FFMPEG_HINT),
        Check(
            "VAAPI (Intel iGPU)",
            "vaapi" in profile.hwaccels and bool(vaapi),
            ", ".join(vaapi) or "hwaccel present, no encoders",
            "Install `intel-media-driver` and `libva-utils`; check `vainfo`.",
        ),
    ]


def python_gpu_checks() -> list[Check]:
    """Optional Python GPU libraries (never required)."""
    torch_cuda = hw.probe_torch_cuda()
    cv_cuda, nvof = hw.probe_cv2_cuda()
    cv_fix = "Arch: `sudo pacman -S python-opencv-cuda cuda` (pip wheels have no CUDA)."
    return [
        Check(
            "torch + CUDA (optional)",
            torch_cuda.available,
            torch_cuda.detail,
            "`uv sync --extra gpu-torch` and install a CUDA-enabled torch build.",
        ),
        Check("OpenCV CUDA (optional)", cv_cuda.available, cv_cuda.detail, cv_fix),
        Check("NVIDIA optical flow (optional)", nvof.available, nvof.detail, cv_fix),
    ]


_FFMPEG_HINT = "Arch: `sudo pacman -S ffmpeg` (official build has nvenc) and the `cuda` package."


def _missing_detail(name: str, directory: object, source: str) -> str:
    if name in tools.FFMPEG_TOOLS:
        return "not found on PATH"
    where = f"{directory} [{source}]" if directory else "no ffglitch dir configured"
    return f"not found ({where}) or on PATH"


def _tool_fix(name: str) -> str:
    if name in tools.FFMPEG_TOOLS:
        return "`sudo pacman -S ffmpeg`"
    return (
        "Get ffglitch from https://ffglitch.org, then "
        "`moshpit-menagerie config set ffglitch_dir /path/to/ffglitch`."
    )


def _ffmpeg_path(ffglitch_dir: str | None) -> str:
    tool = tools.find_tool("ffmpeg", ffglitch_dir)
    return str(tool.path) if tool else "ffmpeg"


def _fail(message: str) -> None:
    console.print(f"[red]error:[/red] {message}")
    raise typer.Exit(1)


# ------------------------------------------------------------------- shared helpers


@app.callback()
def main(
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Log every command.")] = False,
) -> None:
    """moshpit-menagerie: a datamoshing toolkit."""
    level = logging.INFO if verbose else logging.WARNING
    logging.basicConfig(level=level, format="%(levelname)s: %(message)s", force=True)


@contextmanager
def friendly_errors() -> Iterator[None]:
    """Turn expected failures into one readable line and exit status 1."""
    try:
        yield
    except (
        RunnerError,
        ParamError,
        RecipeError,
        EncodeError,
        M4vError,
        FieldError,
        cfg.ConfigError,
    ) as exc:
        _fail(str(exc))


def _progress_printer(status: object) -> object:
    """Return a ``-progress`` callback that updates a rich status line."""

    def update(block: dict[str, str]) -> None:
        frame, speed = block.get("frame", "?"), block.get("speed", "?")
        status.update(f"working... frame {frame} ({speed})")  # type: ignore[attr-defined]

    return update


def _parse_params(pairs: list[str]) -> dict[str, str]:
    params: dict[str, str] = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise ParamError(f"--param {pair!r} must look like KEY=VALUE.")
        params[key.strip()] = value
    return params


# ------------------------------------------------------------------------ normalize


@app.command("normalize")
def normalize_cmd(
    input_path: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="Input video.")],
    output: Annotated[
        Path | None, typer.Option("-o", "--output", help="Copy the .m4v here.")
    ] = None,
    proxy: Annotated[bool, typer.Option("--proxy", help="Build the 480p preview version.")] = False,
    gop: Annotated[
        int | None, typer.Option(help="I-frame interval (default: one I-frame).")
    ] = None,
    ffglitch_dir: FfglitchDirOpt = None,
) -> None:
    """Convert any video into a glitch-ready MPEG-4 Part 2 stream (cached)."""
    with friendly_errors(), console.status("normalizing...") as status:
        clip = normalize_clip(
            input_path, proxy=proxy, gop=gop, ffglitch_dir=ffglitch_dir,
            on_progress=_progress_printer(status),  # type: ignore[arg-type]
        )  # fmt: skip
    result = clip.path
    if output is not None:
        shutil.copyfile(clip.path, output)
        result = output
    console.print(
        f"{result}  ({clip.width}x{clip.height} @ {float(clip.fps):.3f} fps)", soft_wrap=True
    )


# ---------------------------------------------------------------------------- modes


@app.command("modes")
def modes_cmd() -> None:
    """List all modes with their parameters."""
    table = Table(title="modes")
    for column in ("Mode", "Category", "Parameter", "Default", "Range / choices", "Description"):
        table.add_column(column, overflow="fold")
    for mode in all_modes():
        first = True
        for spec in param_specs(mode.Params):
            if spec.name == "regions":
                continue  # common to every mode; mentioned in the footer
            limits = f"{spec.range.lo} .. {spec.range.hi}" if spec.range else ""
            limits = ", ".join(spec.choices) if spec.choices else limits
            table.add_row(
                mode.name if first else "", mode.category if first else "",
                spec.name, str(spec.default), limits, spec.doc,
            )  # fmt: skip
            first = False
        table.add_section()
    console.print(table)
    console.print("Every mode also accepts --region START:END (seconds, repeatable).")


# ------------------------------------------------------------------------------ run


def _render(recipe: Recipe, output: Path, input_path: Path | None, proxy: bool,
            keep_m4v: Path | None, ffglitch_dir: str | None) -> None:  # fmt: skip
    with console.status("rendering...") as status:
        result = pipeline.execute(
            recipe, output, input_path=input_path, proxy=proxy, ffglitch_dir=ffglitch_dir,
            keep_m4v=keep_m4v, on_progress=_progress_printer(status),  # type: ignore[arg-type]
        )  # fmt: skip
    console.print(f"Wrote {result.output}  (encoder: {result.encoder})", soft_wrap=True)
    console.print(f"Recipe: {result.recipe}", soft_wrap=True)


@app.command("run")
def run_cmd(
    mode: Annotated[str, typer.Argument(help="Mode name; see `moshpit-menagerie modes`.")],
    input_path: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="Input video.")],
    output: Annotated[Path, typer.Option("-o", "--output", help="Output video (.mp4/.mkv).")],
    param: Annotated[
        list[str] | None, typer.Option("--param", "-p", help="KEY=VALUE (repeatable).")
    ] = None,
    seed: Annotated[int, typer.Option(help="Random seed.")] = 0,
    region: Annotated[
        list[str] | None, typer.Option(help="START:END seconds (repeatable).")
    ] = None,
    codec: Annotated[str, typer.Option(help=f"One of: {', '.join(CODECS)}.")] = "h264",
    quality: Annotated[int, typer.Option(help="CRF/CQ/QP; lower is better.")] = 20,
    proxy: Annotated[bool, typer.Option("--proxy", help="Render on the 480p proxy.")] = False,
    keep_m4v: Annotated[Path | None, typer.Option(help="Also keep the glitched .m4v.")] = None,
    ffglitch_dir: FfglitchDirOpt = None,
) -> None:
    """Apply a mode to a video."""
    with friendly_errors():
        params: dict[str, object] = dict(_parse_params(param or []))
        if region:
            params["regions"] = region
        recipe = pipeline.build_recipe(
            mode, input_path, params, seed, codec=codec, quality=quality, ffglitch_dir=ffglitch_dir
        )
        _render(recipe, output, None, proxy, keep_m4v, ffglitch_dir)


@recipe_app.command("run")
def recipe_run(
    recipe_path: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="recipe.toml")],
    output: Annotated[Path, typer.Option("-o", "--output", help="Output video.")],
    input_path: Annotated[
        Path | None, typer.Option("--input", help="Override the input clip.")
    ] = None,
    proxy: Annotated[bool, typer.Option("--proxy", help="Render on the 480p proxy.")] = False,
    keep_m4v: Annotated[Path | None, typer.Option(help="Also keep the glitched .m4v.")] = None,
    ffglitch_dir: FfglitchDirOpt = None,
) -> None:
    """Re-render a recipe exactly (same seed, same params)."""
    with friendly_errors():
        _render(Recipe.load(recipe_path), output, input_path, proxy, keep_m4v, ffglitch_dir)


# -------------------------------------------------------------------------- extract


@app.command("extract")
def extract_cmd(
    input_path: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="Input video.")],
    output: Annotated[Path, typer.Option("-o", "--output", help="Motion field file (.npz).")],
    overlay: Annotated[
        Path | None, typer.Option(help="Also write a video with the vectors drawn.")
    ] = None,
    flow: Annotated[
        bool, typer.Option("--flow", help="Use optical flow instead of codec vectors.")
    ] = False,
    flow_backend: Annotated[
        str, typer.Option(help=f"One of: {', '.join(FLOW_BACKENDS)}.")
    ] = "auto",
    allow_download: Annotated[
        bool, typer.Option(help="Allow fetching RAFT weights (once).")
    ] = False,
    proxy: Annotated[bool, typer.Option("--proxy", help="Use the 480p proxy.")] = False,
    ffglitch_dir: FfglitchDirOpt = None,
) -> None:
    """Save a clip's motion vectors as a .npz motion field (and optionally draw them)."""
    with friendly_errors(), console.status("extracting...") as status:
        job = Job(ffglitch_dir, _progress_printer(status))  # type: ignore[arg-type]
        if flow:
            field = extract_flow_field(
                input_path, flow_backend=flow_backend, allow_download=allow_download,
                on_progress=job.on_progress,
            )  # fmt: skip
        else:
            field = extract_codec_field(input_path, proxy=proxy, job=job)
        save_field(
            output, field, {"source": str(input_path), "method": "flow" if flow else "codec"}
        )
        if overlay is not None:
            clip = normalize_clip(input_path, proxy=proxy, ffglitch_dir=ffglitch_dir)
            render_overlay(clip.path, overlay, on_progress=job.on_progress)
    rows, cols = field.grid
    console.print(
        f"Saved {output}: {field.n_frames} frames, {cols}x{rows} macroblocks "
        f"({'optical flow' if flow else 'codec vectors'}, half-pel units)", soft_wrap=True,
    )  # fmt: skip
    if overlay is not None:
        console.print(f"Overlay: {overlay}", soft_wrap=True)


# -------------------------------------------------------------------------- random

InputArg = Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="Input video.")]
RecipeOut = Annotated[Path, typer.Option("-o", "--output", help="Where to write the recipe.toml.")]
SeedOpt = Annotated[int, typer.Option(help="Random seed: the same seed gives the same recipe.")]
PartnerOpt = Annotated[
    Path | None, typer.Option(help="Second clip for cross_mosh / transfer modes.", exists=True)
]
CodecOpt = Annotated[str, typer.Option(help=f"Output codec: {', '.join(CODECS)}.")]


def _duration(input_path: Path) -> float:
    seconds = probe(input_path).duration
    if seconds <= 0:
        raise ParamError(f"Could not read the duration of {input_path}; is it a valid video?")
    return seconds


def _save_recipe(recipe: Recipe, output: Path) -> None:
    recipe.save(output)
    steps = ", ".join(f"{s.mode}" for s in recipe.steps[:6]) + (
        " ..." if len(recipe.steps) > 6 else ""
    )
    console.print(
        f"Wrote {output}  ({len(recipe.steps)} steps: {steps or 'none, all clean'})", soft_wrap=True
    )
    console.print(f"Render it:  moshpit-menagerie recipe run {output} -o out.mp4", soft_wrap=True)


@random_app.command("dice")
def random_dice(
    input_path: InputArg,
    output: RecipeOut,
    seed: SeedOpt = 0,
    partner: PartnerOpt = None,
    n_modes: Annotated[
        int | None, typer.Option(help="1-3 modes (default: the dice decide).")
    ] = None,
    categories: Annotated[
        str, typer.Option(help="Comma-separated: classic,vector,transfer.")
    ] = "classic,vector",
    wildness: Annotated[
        float, typer.Option(min=0.0, max=1.0, help="0 = defaults, 1 = whole ranges.")
    ] = 0.5,
    regions: Annotated[bool, typer.Option(help="Limit some steps to random time ranges.")] = False,
    codec: CodecOpt = "h264",
    quality: Annotated[int, typer.Option(help="CRF/CQ/QP; lower is better.")] = 20,
    ffglitch_dir: FfglitchDirOpt = None,
) -> None:
    """Chaos dice: 1-3 random modes with parameters sampled from their ranges."""
    with friendly_errors():
        recipe = rnd.chaos_dice(
            input_path, seed, partner=str(partner) if partner else None, n_modes=n_modes,
            categories=[c.strip() for c in categories.split(",")], wildness=wildness,
            duration=_duration(input_path), regions=regions, codec=codec, quality=quality,
            ffglitch_dir=ffglitch_dir,
        )  # fmt: skip
        _save_recipe(recipe, output)


@random_app.command("markov")
def random_markov(
    input_path: InputArg,
    output: RecipeOut,
    seed: SeedOpt = 0,
    partner: PartnerOpt = None,
    modes: Annotated[
        str | None, typer.Option(help="Comma-separated mode names (the states).")
    ] = None,
    matrix: Annotated[
        Path | None, typer.Option(help="TOML file: [from] to = weight ...", exists=True)
    ] = None,
    segments: Annotated[int, typer.Option(min=1, help="Number of timeline segments.")] = 8,
    clean: Annotated[bool, typer.Option(help="Add a 'clean' (no effect) state.")] = True,
    stickiness: Annotated[
        float, typer.Option(min=0.0, max=1.0, help="Default chance of staying.")
    ] = 0.3,
    start: Annotated[str | None, typer.Option(help="Starting state.")] = None,
    wildness: Annotated[float, typer.Option(min=0.0, max=1.0)] = 0.5,
    codec: CodecOpt = "h264",
    quality: Annotated[int, typer.Option()] = 20,
    ffglitch_dir: FfglitchDirOpt = None,
) -> None:
    """Markov schedule: segments of the timeline, modes chosen by a transition matrix."""
    with friendly_errors():
        table = tomllib.loads(matrix.read_text()) if matrix else None
        recipe = rnd.markov_schedule(
            input_path, seed, duration=_duration(input_path),
            modes=[m.strip() for m in modes.split(",")] if modes else None, matrix=table,
            n_segments=segments, include_clean=clean, stickiness=stickiness, start=start,
            partner=str(partner) if partner else None, wildness=wildness, codec=codec,
            quality=quality, ffglitch_dir=ffglitch_dir,
        )  # fmt: skip
        _save_recipe(recipe, output)


@random_app.command("logistic")
def random_logistic(
    input_path: InputArg,
    output: RecipeOut,
    seed: SeedOpt = 0,
    partner: PartnerOpt = None,
    mode: Annotated[str, typer.Option(help="Mode to drive.")] = "bloom",
    param: Annotated[
        str | None, typer.Option(help="Parameter to drive (default per mode).")
    ] = None,
    r: Annotated[float, typer.Option(help="Growth rate 2.5-4.0 (chaos above ~3.57).")] = 3.7,
    r_end: Annotated[float | None, typer.Option(help="Sweep r linearly to this value.")] = None,
    x0: Annotated[float, typer.Option(help="Starting value in (0, 1).")] = 0.4,
    slices: Annotated[int, typer.Option(min=1, help="Number of time slices.")] = 24,
    depth: Annotated[float, typer.Option(min=0.0, max=1.0, help="Share of the range used.")] = 0.3,
    threshold: Annotated[float, typer.Option(min=0.0, max=1.0, help="Below this: clean.")] = 0.25,
    max_growth: Annotated[
        float, typer.Option(min=0.0, help="Cap on frames a slice may add, in slices' worth.")
    ] = 1.0,
    codec: CodecOpt = "h264",
    quality: Annotated[int, typer.Option()] = 20,
    ffglitch_dir: FfglitchDirOpt = None,
) -> None:
    """Logistic chaos: intensity follows x <- r x (1-x); sweep r from order to chaos."""
    with friendly_errors():
        recipe = rnd.logistic_chaos(
            input_path, seed, duration=_duration(input_path), mode=mode, param=param, r=r,
            r_end=r_end, x0=x0, n_slices=slices, depth=depth, threshold=threshold,
            max_growth=max_growth,
            partner=str(partner) if partner else None, codec=codec, quality=quality,
            ffglitch_dir=ffglitch_dir,
        )  # fmt: skip
        _save_recipe(recipe, output)


@random_app.command("predator-prey")
def random_predator_prey(
    input_path: InputArg,
    output: RecipeOut,
    seed: SeedOpt = 0,
    partner: PartnerOpt = None,
    mode: Annotated[str, typer.Option(help="Mode to drive.")] = "bloom",
    param: Annotated[
        str | None, typer.Option(help="Parameter to drive (default per mode).")
    ] = None,
    which: Annotated[str, typer.Option(help="prey, predator or ratio.")] = "prey",
    dt: Annotated[
        float, typer.Option(help="Simulated time per slice (bigger = faster cycles).")
    ] = 0.35,
    slices: Annotated[int, typer.Option(min=1)] = 24,
    depth: Annotated[float, typer.Option(min=0.0, max=1.0)] = 0.3,
    threshold: Annotated[float, typer.Option(min=0.0, max=1.0)] = 0.3,
    max_growth: Annotated[
        float, typer.Option(min=0.0, help="Cap on frames a slice may add, in slices' worth.")
    ] = 1.0,
    codec: CodecOpt = "h264",
    quality: Annotated[int, typer.Option()] = 20,
    ffglitch_dir: FfglitchDirOpt = None,
) -> None:
    """Predator-prey: Lotka-Volterra populations become a boom-and-bust glitch envelope."""
    with friendly_errors():
        recipe = rnd.predator_prey(
            input_path, seed, duration=_duration(input_path), which=which, mode=mode,
            param=param, dt=dt, n_slices=slices, depth=depth, threshold=threshold,
            max_growth=max_growth,
            partner=str(partner) if partner else None, codec=codec, quality=quality,
            ffglitch_dir=ffglitch_dir,
        )  # fmt: skip
        _save_recipe(recipe, output)


@random_app.command("mutate")
def random_mutate(
    recipe_path: Annotated[
        Path, typer.Argument(exists=True, dir_okay=False, help="Parent recipe.toml")
    ],
    output: RecipeOut,
    seed: SeedOpt = 0,
    count: Annotated[
        int, typer.Option(min=1, help="Number of mutants (files get .1, .2 ... suffixes).")
    ] = 1,
    sigma: Annotated[
        float, typer.Option(min=0.0, max=1.0, help="Jitter as a share of each range.")
    ] = 0.15,
    p_swap: Annotated[
        float, typer.Option(min=0.0, max=1.0, help="Chance a step changes mode.")
    ] = 0.1,
    ffglitch_dir: FfglitchDirOpt = None,
) -> None:
    """Mutate a recipe: jitter its parameters and occasionally swap a mode."""
    with friendly_errors():
        parent = Recipe.load(recipe_path)
        children = rnd.mutants(
            parent, count, seed, sigma=sigma, p_swap=p_swap, ffglitch_dir=ffglitch_dir
        )
        for i, child in enumerate(children, start=1):
            target = output if count == 1 else output.with_name(f"{output.stem}.{i}{output.suffix}")
            _save_recipe(child, target)
