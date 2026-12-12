"""Select wheels for the interpreter running WheelBudget."""

from __future__ import annotations

import json
import platform
import re
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from packaging.markers import Marker
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.tags import sys_tags
from packaging.utils import (
    InvalidWheelFilename,
    canonicalize_name,
    parse_wheel_filename,
)

from .wheels import Source, public_url, read_metadata, wheel_name


@dataclass
class Selection:
    title: str
    root: Path
    sources: list[Source] = field(default_factory=list)
    unknown: list[dict[str, str]] = field(default_factory=list)
    revision_url: str | None = None

    def skip(self, name: str, reason: str):
        self.unknown.append({"name": name, "reason": reason})


@lru_cache(maxsize=1)
def tag_ranks():
    return {tag: index for index, tag in enumerate(sys_tags())}


def compatible(name: str):
    try:
        _, _, build, tags = parse_wheel_filename(name)
    except InvalidWheelFilename:
        return None
    ranks = tag_ranks()
    rank = min((ranks[t] for t in tags if t in ranks), default=None)
    return (rank, build) if rank is not None else None


def choose_wheel(entries: list[dict], base: Path) -> Source | None:
    candidates = []
    for entry in entries:
        url, path = entry.get("url"), entry.get("path")
        name = (
            entry.get("name")
            or entry.get("filename")
            or (wheel_name(url) if url else Path(path or "").name)
        )
        score = compatible(name)
        if score is not None:
            candidates.append((score, name, entry))
    if not candidates:
        return None
    # Prefer the most specific supported tag, then the latest build with that tag.
    best_rank = min(score[0] for score, _, _ in candidates)
    _, name, entry = max(
        (row for row in candidates if row[0][0] == best_rank),
        key=lambda row: (row[0][1], row[1]),
    )
    if "path" in entry:
        location = (base / entry["path"]).resolve()
        if not location.is_relative_to(base.resolve()):
            raise ValueError("locked local wheel points outside the project")
    elif entry.get("url"):
        location = public_url(entry["url"])
    else:
        raise ValueError("locked wheel has no path or URL")
    size = entry.get("size")
    if size is not None and (type(size) is not int or size <= 0):
        raise ValueError("invalid locked wheel size")
    return Source(name, location, size)


def read_pylock(data: dict, root: Path, title: str, extras: list[str]) -> Selection:
    if str(data.get("lock-version", "")).split(".")[0] != "1":
        raise ValueError("expected a PEP 751 version 1 lock")
    if not isinstance(data.get("packages"), list):
        raise ValueError("pylock has no packages array")
    if set(extras) - set(data.get("extras", [])):
        raise ValueError("requested extra is not declared by this pylock")
    context = {
        "extras": frozenset(extras),
        "dependency_groups": frozenset(data.get("default-groups", [])),
    }

    def matches(marker: str):
        return Marker(marker).evaluate(environment=context, context="lock_file")

    if platform.python_version() not in SpecifierSet(data.get("requires-python", "")):
        raise ValueError("this interpreter does not match the lock's requires-python")
    if data.get("environments") and not any(matches(m) for m in data["environments"]):
        raise ValueError("this platform is outside the environments in the lock")
    result = Selection(title, root)
    seen = set()
    for package in data["packages"]:
        if package.get("marker") and not matches(package["marker"]):
            continue
        name = canonicalize_name(package["name"])
        if name in seen:
            raise ValueError(
                f"lock selects multiple versions of {name} for this environment"
            )
        seen.add(name)
        if platform.python_version() not in SpecifierSet(
            package.get("requires-python", "")
        ):
            result.skip(name, "package requires a different Python version")
            continue
        archives = package.get("wheels", [])
        if "archive" in package:
            archives = [package["archive"]]
        try:
            source = choose_wheel(archives, root)
        except ValueError as error:
            result.skip(name, str(error))
            continue
        if source:
            result.sources.append(source)
        else:
            reason = (
                "local directory or workspace project; build size unknown"
                if "directory" in package
                else "version-control source; build size unknown"
                if "vcs" in package
                else "no binary wheel matching this interpreter"
            )
            result.skip(name, reason)
    return result


def resolve_requirements(path: Path, extras: list[str]) -> Selection:
    if extras:
        raise ValueError(
            "specify extras in the requirements file, for example httpx[socks]"
        )
    uv = shutil.which("uv")
    if not uv:
        raise ValueError("requirements resolution needs uv on PATH")
    requirements = []
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        text = re.split(r"\s+#", line, maxsplit=1)[0].strip()
        if not text or text.startswith("#"):
            continue
        try:
            requirement = Requirement(text)
            if requirement.url:
                raise ValueError("direct source")
        except ValueError:
            raise ValueError(
                f"line {number}: expected a package requirement; export a pylock.toml for direct sources, includes or pip options"
            ) from None
        requirements.append(str(requirement))
    if not requirements:
        return Selection("Empty requirements", path.parent)
    command = [
        uv,
        "pip",
        "compile",
        "-",
        "--format",
        "pylock.toml",
        "--only-binary",
        ":all:",
        "--no-header",
        "--no-sources",
        "--no-python-downloads",
        "--no-progress",
        "--python",
        sys.executable,
    ]
    done = subprocess.run(
        command,
        cwd=path.parent,
        input="\n".join(requirements) + "\n",
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    if done.returncode:
        raise ValueError(
            "uv could not resolve binary wheels for these requirements; check index access, "
            "dependency conflicts and source-only packages"
        )
    return read_pylock(
        tomllib.loads(done.stdout),
        path.parent,
        "requirements · resolved wheel dependencies",
        [],
    )


def from_project(
    path: Path, extras: list[str], resolve: bool = False, isolated: bool = False
) -> Selection:
    resolved = path.resolve()
    if resolved.is_dir():
        if (resolved / "uv.lock").is_file():
            resolved /= "uv.lock"
        elif (resolved / "pylock.toml").is_file():
            resolved /= "pylock.toml"
        elif (resolved / "requirements.txt").is_file():
            resolved /= "requirements.txt"
        else:
            raise ValueError(
                "directory needs uv.lock, pylock.toml or requirements.txt; a wheel path also works"
            )
    if not resolved.is_file():
        raise ValueError(f"input file does not exist: {resolved.name}")
    if resolved.suffix.lower() in {".txt", ".in"}:
        if not resolve:
            raise ValueError(
                "plain requirements need online resolution; add --resolve or provide a frozen lock"
            )
        return resolve_requirements(resolved, extras)
    if resolve:
        raise ValueError("--resolve is for plain requirements files")
    if resolved.name == "uv.lock":
        uv = shutil.which("uv")
        if not uv:
            raise ValueError(
                "uv.lock requires uv on PATH; an exported pylock.toml works independently"
            )
        command = [
            uv,
            "export",
            "--frozen",
            "--offline",
            "--no-python-downloads",
            "--format",
            "pylock.toml",
            "--no-default-groups",
            "--no-emit-project",
            "--no-header",
            "--project",
            str(resolved.parent),
        ]
        if isolated:
            command.extend(
                ["--no-config", "--cache-dir", str(resolved.parent / ".probe-cache")]
            )
        for extra in extras:
            command.extend(["--extra", extra])
        done = subprocess.run(
            command, capture_output=True, encoding="utf-8", errors="replace", timeout=45
        )
        if done.returncode:
            detail = done.stderr.strip().splitlines()
            raise ValueError(
                "uv could not export the frozen lock: "
                + (detail[-1] if detail else "export failed")
            )
        return read_pylock(
            tomllib.loads(done.stdout),
            resolved.parent,
            "uv.lock · runtime dependencies",
            [],
        )
    if resolved.name == "pylock.toml" or (
        resolved.name.startswith("pylock.") and resolved.suffix == ".toml"
    ):
        with resolved.open("rb") as stream:
            return read_pylock(
                tomllib.load(stream), resolved.parent, resolved.name, extras
            )
    if resolved.suffix.lower() == ".whl":
        if extras:
            raise ValueError("--extra applies to lock files")
        result = Selection("Direct wheel only", resolved.parent)
        if compatible(resolved.name) is None:
            result.skip(resolved.name, "wheel does not match this interpreter")
        else:
            result.sources.append(Source(resolved.name, resolved))
        return result
    raise ValueError("expected uv.lock, pylock.toml, or a .whl file")


def pypi(spec: str) -> Selection:
    requirement = Requirement(spec)
    specs = list(requirement.specifier)
    if (
        requirement.url
        or requirement.extras
        or requirement.marker
        or len(specs) != 1
        or specs[0].operator != "=="
        or "*" in specs[0].version
    ):
        raise ValueError("--pypi expects a single exact pin, for example torch==2.8.0")
    url = f"https://pypi.org/pypi/{quote(requirement.name, safe='')}/{quote(specs[0].version, safe='')}/json"
    raw = read_metadata(url, 8 * 1024**2)
    release = json.loads(raw)
    candidates = [
        entry
        for entry in release["urls"]
        if entry["packagetype"] == "bdist_wheel"
        and platform.python_version()
        in SpecifierSet(entry.get("requires_python") or "")
    ]
    result = Selection("Direct PyPI wheel only · dependencies excluded", Path.cwd())
    source = choose_wheel(candidates, result.root)
    if source:
        result.sources.append(source)
    else:
        result.skip(requirement.name, "no matching binary wheel on PyPI")
    return result
