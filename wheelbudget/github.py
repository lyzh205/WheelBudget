"""Read manifests from one public GitHub commit without cloning the repository."""

from __future__ import annotations

import json
import re
import tempfile
import tomllib
from dataclasses import replace
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit

from packaging.utils import canonicalize_name

from .inputs import from_project
from .wheels import public_url, read_metadata


def repository(url: str) -> str | None:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc.lower() != "github.com":
        return None
    match = re.fullmatch(r"/([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)/?", parts.path)
    if not match:
        return None
    owner, name = match.groups()
    name = name.removesuffix(".git")
    if name in {"", ".", ".."}:
        raise ValueError("invalid GitHub repository name")
    return f"{owner}/{name}"


def minimal_project(metadata: bytes) -> str:
    # uv needs a project identity for its frozen graph. Never adopt remote tool configuration.
    project = tomllib.loads(metadata.decode("utf-8"))["project"]
    name = canonicalize_name(project["name"], validate=True)
    lines = ["[project]", "name = " + json.dumps(name), 'version = "0"']
    if "requires-python" in project:
        lines.append("requires-python = " + json.dumps(project["requires-python"]))
    lines.append("[project.optional-dependencies]")
    for extra in project.get("optional-dependencies", {}):
        lines.append(json.dumps(canonicalize_name(extra, validate=True)) + " = []")
    return "\n".join(lines) + "\n"


def from_github(repo: str, ref: str, extras: list[str], resolve: bool):
    if not ref or len(ref) > 255:
        raise ValueError("invalid Git reference")
    digest = r"(?:[0-9a-f]{40}|[0-9a-f]{64})"
    if re.fullmatch(digest, ref):
        revision = ref
    else:
        api = f"https://api.github.com/repos/{repo}/commits/{quote(ref, safe='')}"
        try:
            revision = (
                read_metadata(api, 128, {"Accept": "application/vnd.github.sha"})
                .decode("ascii")
                .strip()
            )
        except HTTPError as error:
            if error.code in {403, 429}:
                raise ValueError(
                    "GitHub refused the public API request; try a local lock or retry later"
                ) from error
            if error.code == 404:
                raise ValueError(
                    "public GitHub repository or reference was not found"
                ) from error
            raise
        if not re.fullmatch(digest, revision):
            raise ValueError("GitHub returned an invalid commit identifier")
    base = f"https://raw.githubusercontent.com/{repo}/{revision}/"
    with tempfile.TemporaryDirectory(prefix="wheelbudget-manifest-") as folder:
        root = Path(folder).resolve()
        if root.parent != Path(tempfile.gettempdir()).resolve():
            raise ValueError("unexpected manifest location")
        for name in ("pylock.toml", "uv.lock", "requirements.txt"):
            try:
                body = read_metadata(base + name, 12 * 1024**2)
            except HTTPError as error:
                if error.code == 404:
                    continue
                raise
            if name == "requirements.txt" and not resolve:
                raise ValueError(
                    "this repository has plain requirements; add --resolve to query the package index"
                )
            path = root / name
            path.write_bytes(body)
            if name == "uv.lock":
                try:
                    config = minimal_project(read_metadata(base + "pyproject.toml", 1024**2))
                except (KeyError, HTTPError) as error:
                    raise ValueError(
                        "this workspace needs a local checkout to identify the root project"
                    ) from error
                (root / "pyproject.toml").write_text(config, encoding="utf-8")
            selection = from_project(
                path,
                extras,
                resolve=(resolve and name == "requirements.txt"),
                isolated=True,
            )
            break
        else:
            raise ValueError(
                "no root pylock.toml, uv.lock or requirements.txt found in this public repository"
            )
        remote_sources = []
        for source in selection.sources:
            if isinstance(source.location, Path):
                selection.skip(
                    source.name,
                    "local wheel is unavailable in a manifest-only GitHub scan",
                )
                continue
            try:
                public_url(source.location, registry_only=True)
            except ValueError as error:
                selection.skip(source.name, str(error))
                continue
            remote_sources.append(replace(source, public_registry=True))
        selection.sources = remote_sources
        selection.root = Path.cwd()
        selection.title = f"{repo} @ {revision[:10]} · {name}"
        selection.revision_url = f"https://github.com/{repo}/tree/{revision}"
        return selection
