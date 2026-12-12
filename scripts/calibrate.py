"""Reproduce cold, warm and cross-volume uv installs with a disposable 12 MiB wheel."""

import argparse
import base64
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import ExitStack
from pathlib import Path

MIB = 1024**2


def fixture(root):
    name = "wheelbudget_fixture"
    dist = name + "-1.0.dist-info/"
    file = root / (name + "-1.0-py3-none-any.whl")
    payload = random.Random(42).randbytes(MIB) + b"w" * (11 * MIB)
    members = {
        name + "/__init__.py": b"",
        name + "/payload.bin": payload,
        dist
        + "WHEEL": b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        dist
        + "METADATA": b"Metadata-Version: 2.1\nName: wheelbudget-fixture\nVersion: 1.0\n",
    }
    lines = []
    for path, data in members.items():
        digest = (
            base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
        )
        lines.append(f"{path},sha256={digest},{len(data)}")
    members[dist + "RECORD"] = ("\n".join(lines + [dist + "RECORD,,"]) + "\n").encode()
    with zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, data in members.items():
            archive.writestr(path, data)
    return file, sum(map(len, members.values()))


def run_case(uv, wheel, workspace, target_root, cache, label):
    target = target_root / label
    env = dict(
        os.environ,
        UV_CACHE_DIR=str(cache),
        UV_PYTHON_DOWNLOADS="never",
        UV_NO_PROGRESS="1",
        UV_OFFLINE="1",
        UV_NO_CONFIG="1",
    )
    subprocess.run(
        [uv, "venv", "--python", sys.executable, str(target)],
        cwd=workspace,
        env=env,
        capture_output=True,
        check=True,
        timeout=45,
    )
    interpreter = target / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    locations = {"cache": workspace}
    if workspace.stat().st_dev != target_root.stat().st_dev:
        locations["target"] = target_root
    baseline = {k: shutil.disk_usage(p).free for k, p in locations.items()}
    peaks = dict.fromkeys(locations, 0)
    cache_before = next(cache.glob("archive-*/*/wheelbudget_fixture/payload.bin"), None)
    command = [
        uv,
        "pip",
        "install",
        "--offline",
        "--no-index",
        "--no-deps",
        "--link-mode",
        "hardlink",
        "--python",
        str(interpreter),
        str(wheel),
    ]
    start = time.monotonic()
    with subprocess.Popen(
        command,
        cwd=workspace,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    ) as proc:
        while True:
            for key, path in locations.items():
                peaks[key] = max(
                    peaks[key], baseline[key] - shutil.disk_usage(path).free
                )
            if proc.poll() is not None:
                break
            if time.monotonic() - start > 60:
                proc.kill()
                raise TimeoutError("uv fixture install timed out")
            time.sleep(0.01)
        if proc.returncode:
            raise RuntimeError(proc.stderr.read().decode(errors="replace"))
    installed = next(target.rglob("wheelbudget_fixture/payload.bin"))
    archived = next(cache.glob("archive-*/*/wheelbudget_fixture/payload.bin"), None)
    if archived is None:
        raise RuntimeError("cannot locate fixture in this uv version's archive layout")
    shared = installed.samefile(archived)
    return {
        "case": label,
        "initial_cache_hit": cache_before is not None,
        "shares_payload_file": shared,
        "new_payload_bytes": (0 if cache_before else archived.stat().st_size)
        + (0 if shared else installed.stat().st_size),
        "sampled_peak_free_space_drop_bytes": peaks,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--other-root",
        type=Path,
        help="existing writable directory on a second filesystem",
    )
    args = parser.parse_args()
    uv = shutil.which("uv")
    if not uv:
        parser.error("uv is required for the calibration")
    base = Path(tempfile.gettempdir()).resolve()
    with ExitStack() as stack:

        def scratch(parent):
            parent = parent.resolve(strict=True)
            temp = Path(
                stack.enter_context(
                    tempfile.TemporaryDirectory(dir=parent, prefix="wheelbudget-cal-")
                )
            ).resolve()
            if temp.parent != parent:
                raise ValueError("unexpected fixture location")
            return temp

        workspace = scratch(base)
        wheel, expanded = fixture(workspace)
        cache = workspace / "cache"
        cases = [
            run_case(uv, wheel, workspace, workspace, cache, k)
            for k in ("cold-same", "warm-same")
        ]
        if args.other_root:
            other = scratch(args.other_root)
            if other.stat().st_dev == workspace.stat().st_dev:
                parser.error("--other-root must be on a different filesystem")
            cases.append(
                run_case(
                    uv, wheel, workspace, other, workspace / "cache-cross", "cold-cross"
                )
            )
        print(
            json.dumps(
                {
                    "uv": subprocess.check_output([uv, "--version"], text=True).strip(),
                    "wheel_bytes": wheel.stat().st_size,
                    "expanded_bytes": expanded,
                    "cases": cases,
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
