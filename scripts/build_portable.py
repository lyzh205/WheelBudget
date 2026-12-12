"""Build a portable Python zipapp with the dependency and licenses from uv.lock."""

import hashlib
import io
import os
import tempfile
import tomllib
import zipfile
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


def add(archive, name, body):
    entry = zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0))
    entry.create_system = 3
    entry.external_attr = 0o100644 << 16
    archive.writestr(entry, body, compress_type=zipfile.ZIP_DEFLATED)


def main():
    with (ROOT / "uv.lock").open("rb") as stream:
        lock = tomllib.load(stream)
    package = next(p for p in lock["package"] if p["name"] == "packaging")
    wheel = next(w for w in package["wheels"] if w["url"].endswith("py3-none-any.whl"))
    with urlopen(
        Request(wheel["url"], headers={"User-Agent": "WheelBudget-build"}), timeout=30
    ) as stream:
        payload = stream.read(wheel["size"] + 1)
    if (
        len(payload) != wheel["size"]
        or "sha256:" + hashlib.sha256(payload).hexdigest() != wheel["hash"]
    ):
        raise ValueError("packaging wheel differs from the lock")
    destination = ROOT / "dist" / "wheelbudget.pyz"
    destination.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as temporary:
        tmp = Path(temporary.name)
    try:
        with (
            zipfile.ZipFile(tmp, "w") as archive,
            zipfile.ZipFile(io.BytesIO(payload)) as dependency,
        ):
            add(
                archive,
                "__main__.py",
                "from wheelbudget.cli import main\nraise SystemExit(main())\n",
            )
            add(archive, "WHEELBUDGET-LICENSE", (ROOT / "LICENSE").read_bytes())
            for path in sorted((ROOT / "wheelbudget").glob("*")):
                if path.suffix in {".py", ".html"}:
                    add(archive, "wheelbudget/" + path.name, path.read_bytes())
            for name in sorted(dependency.namelist()):
                if not name.endswith("/") and (
                    name.startswith("packaging/") or ".dist-info/" in name
                ):
                    add(archive, name, dependency.read(name))
        os.replace(tmp, destination)
    finally:
        tmp.unlink(missing_ok=True)
    print(
        f"{destination.name} ({destination.stat().st_size:,} bytes), packaging {package['version']}"
    )


if __name__ == "__main__":
    main()
