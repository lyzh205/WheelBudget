from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from importlib.resources import files
from pathlib import Path

from . import __version__
from .budget import cache_location, demo_report, report, volume_for
from .github import from_github, repository
from .inputs import Selection, compatible, from_project, pypi
from .wheels import Source, measure, problem, public_url, wheel_name

EXIT_CODES = {"fits": 0, "short": 1, "incomplete": 2, "tight": 3}


def human(size):
    for suffix in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(size) < 1024 or suffix == "TiB":
            return f"{size:.2f} {suffix}" if suffix != "B" else f"{size:.0f} B"
        size /= 1024


def inspect_one(source):
    try:
        return measure(source), None
    except (
        OSError,
        ValueError,
        OverflowError,
        zipfile.BadZipFile,
        NotImplementedError,
    ) as error:
        return None, {"name": source.name, "reason": problem(error)}


def scan(args):
    reserve = args.reserve_mib * 1024**2
    copy = args.link_mode == "copy"
    if args.demo:
        return demo_report(args.warm, copy, reserve)
    if args.pypi:
        selection = pypi(args.pypi)
    elif args.input and (repo := repository(args.input)):
        selection = from_github(repo, args.ref or "HEAD", args.extra, args.resolve)
    elif args.input and args.input.startswith("https://"):
        location = public_url(args.input)
        name = wheel_name(location)
        selection = Selection("Direct wheel only", Path.cwd())
        if compatible(name) is None:
            selection.skip(name, "wheel does not match this interpreter")
        else:
            selection.sources.append(Source(name, location))
    else:
        selection = from_project(Path(args.input or "."), args.extra, args.resolve)
    project_env = Path(os.environ.get("UV_PROJECT_ENVIRONMENT") or ".venv").expanduser()
    target = volume_for(args.target or selection.root / project_env)
    cache = volume_for(args.cache_dir or cache_location(selection.root))
    staging = volume_for(args.staging) if args.staging else cache
    wheels, unknown = [], list(selection.unknown)
    with ThreadPoolExecutor(max_workers=6) as pool:
        for measured, failure in pool.map(inspect_one, selection.sources):
            if failure:
                unknown.append(failure)
            else:
                wheels.append(measured)
    result = report(
        selection.title,
        wheels,
        unknown,
        cache,
        target,
        staging,
        fixed_staging=bool(args.staging),
        warm=args.warm,
        copy=copy,
        reserve=reserve,
    )
    if selection.revision_url:
        result["revision_url"] = selection.revision_url
    return result


def as_text(data):
    current = data["scenarios"][data["selected"]]
    title = f"WheelBudget | {data['title']}"
    lines = [
        title,
        f"{data['status'].upper()}  {'(simulated free space)' if data['demo'] else ''}".rstrip(),
        f"{len(data['wheels'])} wheels | {human(data['download'])} compressed | "
        f"{human(data['expanded'])} expanded | {len(data['unknown'])} unknown",
        "",
        "Volume / roles      Free       Payload       Allowance       Status",
    ]
    for row in current["volumes"]:
        lines.append(
            f"{row['volume']} ({', '.join(row['roles'])})  {human(row['free'])}  "
            f"{human(row['payload'])}  {human(row['allowance'])}  {row['status'].upper()}"
        )
        if row["status"] == "short":
            lines.append(
                f"  Payload exceeds free space by {human(row['payload'] - row['free'])}."
            )
    if data["can_relocate"] and not data["unknown"]:
        other = data["scenarios"][data["selected"].replace("current", "relocated")]
        lines.append(f"\nCache on target volume: {other['status'].upper()} (what-if).")
        if other["status"] == "fits" and current["status"] != "fits":
            lines.append(
                "Set UV_CACHE_DIR to a directory on the target volume before installing."
            )
    if data["wheels"]:
        lines.append("\nLargest expanded wheels:")
        for wheel in data["wheels"][:3]:
            lines.append(f"  {human(wheel['expanded']):>12}  {wheel['name']}")
    for entry in data["unknown"][:8]:
        lines.append(f"  ? {entry['name']}: {entry['reason']}")
    if len(data["unknown"]) > 8:
        lines.append("  See --json or --html for the full list.")
    state = (
        "warm (all wheels cached)"
        if data["selected"].endswith("warm")
        else "cold (empty wheel cache)"
    )
    lines.append(
        f"\nAssumptions: {state}; new environment; link mode: {data['link_mode']}."
    )
    lines.append(
        f"Allowance includes possible copies, retained archives and {human(data['reserve'])} "
        "reserve per active volume. Source builds and model weights are outside this estimate."
    )
    return "\n".join(lines)


def write_html(path: Path, data):
    if path.suffix.lower() not in {".htm", ".html"}:
        raise ValueError("--html needs an .html or .htm output path")
    if path.exists():
        with path.open("rb") as existing:
            if b'<meta name="generator" content="WheelBudget">' not in existing.read(
                2048
            ):
                raise ValueError("an unrelated output file already exists")
    template = files("wheelbudget").joinpath("report.html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=True, separators=(",", ":")).replace(
        "<", r"\u003c"
    )
    document = template.replace("__WHEELBUDGET_DATA__", payload)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
    ) as temp:
        temporary = Path(temp.name)
        try:
            temp.write(document)
        except BaseException:
            temp.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="wheelbudget",
        description="Check which filesystem may fill up before installing Python wheels.",
    )
    parser.add_argument(
        "input",
        nargs="?",
        help="public GitHub repo URL, project directory, manifest or wheel",
    )
    parser.add_argument(
        "--ref", help="GitHub branch, tag or commit (default: repository HEAD)"
    )
    parser.add_argument(
        "--pypi",
        metavar="NAME==VERSION",
        help="inspect one PyPI wheel, excluding dependencies",
    )
    parser.add_argument(
        "--demo", action="store_true", help="run the offline two-drive example"
    )
    parser.add_argument(
        "--target",
        type=Path,
        help="planned environment directory (default: project/.venv)",
    )
    parser.add_argument(
        "--cache-dir", type=Path, help="planned uv wheel cache (default: uv cache dir)"
    )
    parser.add_argument(
        "--staging",
        type=Path,
        help="override volume for the compressed archive allowance",
    )
    parser.add_argument(
        "--extra",
        action="append",
        default=[],
        help="include a declared project extra (repeatable)",
    )
    parser.add_argument(
        "--resolve",
        action="store_true",
        help="use uv to resolve plain requirements online, including transitive wheel dependencies",
    )
    parser.add_argument(
        "--warm",
        action="store_true",
        help="assume all selected wheels are already cached",
    )
    parser.add_argument(
        "--link-mode",
        choices=("auto", "copy"),
        default="copy" if os.getenv("UV_LINK_MODE") == "copy" else "auto",
    )
    parser.add_argument(
        "--reserve-mib",
        type=int,
        default=256,
        metavar="MiB",
        help="extra headroom per active filesystem (default: 256)",
    )
    parser.add_argument(
        "--json", action="store_true", help="print a machine-readable report"
    )
    parser.add_argument(
        "--html", type=Path, help="write a self-contained interactive report"
    )
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)
    if sum(map(bool, (args.input, args.demo, args.pypi))) > 1:
        parser.error("choose one project, wheel, --pypi or --demo")
    if args.reserve_mib < 0:
        parser.error("--reserve-mib must be nonnegative")
    try:
        remote_repo = (
            repository(args.input)
            if args.input and args.input.startswith("https://")
            else None
        )
    except ValueError as error:
        parser.error(str(error))
    direct_url = (args.input or "").startswith("https://") and not remote_repo
    if args.ref and not remote_repo:
        parser.error("--ref applies to a public GitHub repository URL")
    if args.extra and (args.demo or args.pypi or direct_url):
        parser.error("--extra applies to lock files")
    if args.resolve and (args.demo or args.pypi or direct_url):
        parser.error("--resolve applies to plain requirements files")
    if args.demo and (args.target or args.cache_dir or args.staging):
        parser.error(
            "--demo uses simulated volumes; specify a real input to inspect actual paths"
        )
    try:
        data = scan(args)
        if args.html:
            write_html(args.html, data)
        print(
            json.dumps(data, ensure_ascii=True, indent=2)
            if args.json
            else as_text(data)
        )
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.TimeoutExpired,
    ) as error:
        print(f"wheelbudget: {problem(error)}", file=sys.stderr)
        return 2
    return 0 if args.demo else EXIT_CODES[data["status"]]
