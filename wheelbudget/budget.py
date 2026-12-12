"""Estimate incremental logical bytes per filesystem under explicit assumptions."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from .wheels import Measurement


@dataclass(frozen=True)
class Volume:
    key: str
    label: str
    free: int


def volume_for(path: Path) -> Volume:
    path = path.expanduser().resolve()
    while not path.exists():
        if path == path.parent:
            raise ValueError(f"unavailable filesystem: {path}")
        path = path.parent
    if not path.is_dir():
        raise ValueError(f"expected a directory: {path}")
    device = path.stat().st_dev
    mount = path
    while mount.parent != mount and mount.parent.stat().st_dev == device:
        mount = mount.parent
    return Volume(str(device), str(mount), shutil.disk_usage(path).free)


def cache_location(root: Path) -> Path:
    uv = shutil.which("uv")
    if uv:
        result = subprocess.run(
            [uv, "cache", "dir"],
            cwd=root,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        if result.returncode == 0 and result.stdout.strip():
            return Path(result.stdout.strip())
    if os.getenv("UV_CACHE_DIR"):
        return Path(os.environ["UV_CACHE_DIR"])
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"]) / "uv" / "cache"
    return Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache") / "uv"


def scenario(
    download: int,
    expanded: int,
    cache: Volume,
    target: Volume,
    staging: Volume,
    warm: bool,
    copy: bool,
    reserve: int,
):
    rows = {}
    for role, volume in (("cache", cache), ("target", target), ("staging", staging)):
        row = rows.setdefault(
            volume.key,
            {
                "volume": volume.label,
                "roles": [],
                "free": volume.free,
                "payload": 0,
                "allowance": 0,
            },
        )
        row["roles"].append(role)
    if not warm:
        rows[cache.key]["payload"] += expanded
    if copy or cache.key != target.key:
        rows[target.key]["payload"] += expanded
    for row in rows.values():
        row["allowance"] = row["payload"]
    if not copy and cache.key == target.key:
        rows[target.key]["allowance"] += (
            expanded  # copy fallback on the same filesystem
        )
    if not warm:
        rows[staging.key]["allowance"] += download  # if compressed wheels coexist
    for row in rows.values():
        if row["allowance"]:
            row["allowance"] += reserve
        row["margin"] = row["free"] - row["allowance"]
        row["status"] = (
            "short"
            if row["free"] < row["payload"]
            else "tight"
            if row["margin"] < 0
            else "fits"
        )
    values = list(rows.values())
    status = max(
        (row["status"] for row in values), key=("fits", "tight", "short").index
    )
    return {"status": status, "volumes": values}


def report(
    title: str,
    wheels: list[Measurement],
    unknown: list[dict],
    cache: Volume,
    target: Volume,
    staging: Volume,
    *,
    fixed_staging: bool,
    warm: bool,
    copy: bool,
    reserve: int,
    demo: bool = False,
):
    download = sum(w.download for w in wheels)
    expanded = sum(w.expanded for w in wheels)
    scenarios = {}
    for layout in ("current", "relocated"):
        location = cache if layout == "current" else target
        scratch = staging if fixed_staging else location
        for state in ("cold", "warm"):
            scenarios[f"{layout}-{state}"] = scenario(
                download,
                expanded,
                location,
                target,
                scratch,
                state == "warm",
                copy,
                reserve,
            )
    selected = "current-warm" if warm else "current-cold"
    known_status = scenarios[selected]["status"]
    status = (
        "short"
        if known_status == "short"
        else "incomplete"
        if unknown
        else known_status
    )
    return {
        "schema": 1,
        "title": title,
        "demo": demo,
        "status": status,
        "selected": selected,
        "download": download,
        "expanded": expanded,
        "metadata_read": sum(w.metadata_read for w in wheels),
        "reserve": reserve,
        "link_mode": "copy" if copy else "share if supported",
        "fixed_staging": fixed_staging,
        "can_relocate": cache.key != target.key,
        "scenarios": scenarios,
        "wheels": [asdict(w) for w in sorted(wheels, key=lambda w: -w.expanded)],
        "unknown": unknown,
    }


def demo_report(warm: bool, copy: bool, reserve: int):
    cache = Volume("demo-system", "C:\\", 768 * 1024**2)
    target = Volume("demo-project", "D:\\", 8 * 1024**3)
    wheels = [
        Measurement(
            "torch-2.8.0-cp311-cp311-win_amd64.whl",
            241366752,
            1281773951,
            1130894,
            11479,
        ),
        Measurement(
            "numpy-2.2.6-cp311-cp311-win_amd64.whl", 12907455, 43350894, 90129, 1024
        ),
    ]
    return report(
        "Windows · PyTorch + NumPy",
        wheels,
        [],
        cache,
        target,
        cache,
        fixed_staging=False,
        warm=warm,
        copy=copy,
        reserve=reserve,
        demo=True,
    )
