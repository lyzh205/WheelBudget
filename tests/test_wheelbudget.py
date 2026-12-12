import io
import json
import re
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from urllib.error import URLError
from unittest.mock import patch

from wheelbudget.budget import Volume, demo_report, report, scenario, volume_for
from wheelbudget.cli import main, write_html
from wheelbudget.inputs import from_project, read_pylock
from wheelbudget.wheels import Measurement, RangeFile, Source, measure


def sample_wheel():
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as wheel:
        wheel.writestr("sample/data.bin", b"z" * 131072)
        wheel.writestr("sample-1.0.dist-info/WHEEL", "Wheel-Version: 1.0\n")
    return stream.getvalue()


class Response(io.BytesIO):
    def __init__(self, body, status, headers):
        super().__init__(body)
        self.status, self.headers = status, headers


class ReaderTests(unittest.TestCase):
    def test_remote_matches_full_zip_and_rejects_bad_ranges(self):
        blob = sample_wheel()
        reads = []

        def fetch(url, headers, **kwargs):
            start, end = map(
                int, re.fullmatch(r"bytes=(\d+)-(\d+)", headers["Range"]).groups()
            )
            reads.append((start, end))
            return Response(
                blob[start : end + 1],
                206,
                {"Content-Range": f"bytes {start}-{end}/{len(blob)}"},
            )

        with patch("wheelbudget.wheels.open_url", fetch):
            measured = measure(Source("sample", "https://example.org/sample.whl"))
        self.assertEqual(measured.download, len(blob))
        self.assertEqual(measured.expanded, 131072 + len("Wheel-Version: 1.0\n"))
        self.assertLess(measured.metadata_read, len(blob) // 100)
        self.assertEqual(reads[0], (0, 0))
        rejected = Response(blob, 200, {})
        with patch("wheelbudget.wheels.open_url", return_value=rejected):
            with self.assertRaisesRegex(ValueError, "honor"):
                RangeFile("https://example.org/file.whl", None)
        mismatched = Response(b"z", 206, {"Content-Range": "bytes 1-1/20"})
        with patch("wheelbudget.wheels.open_url", return_value=mismatched):
            with self.assertRaisesRegex(ValueError, "changed"):
                RangeFile("https://example.org/file.whl", None)

    def test_local_measurement_and_lock_size_mismatch(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "sample-1-py3-none-any.whl"
            file.write_bytes(sample_wheel())
            self.assertEqual(measure(Source(file.name, file)).metadata_read, 0)
            with self.assertRaisesRegex(ValueError, "size differs"):
                measure(Source(file.name, file, 10))
            with self.assertRaises(ValueError):
                RangeFile("file:///someone/file.whl", 100)

    def test_transient_failure_retries_the_range_and_preserves_underlying_reason(self):
        headers = {"Content-Range": "bytes 0-0/100"}
        with (
            patch("wheelbudget.wheels.time.sleep"),
            patch(
                "wheelbudget.wheels.open_url",
                side_effect=[URLError("reset"), Response(b"x", 206, headers)],
            ) as fetch,
        ):
            self.assertEqual(RangeFile("https://example.org/file.whl", None).size, 100)
            self.assertEqual(fetch.call_count, 2)
        with (
            patch("wheelbudget.wheels.time.sleep"),
            patch("wheelbudget.wheels.open_url", side_effect=URLError("reset")),
        ):
            with self.assertRaisesRegex(ValueError, "network interrupted"):
                RangeFile("https://example.org/file.whl", None)


class LockTests(unittest.TestCase):
    def test_plain_requirements_resolution_is_explicit_and_binary_only(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "requirements.txt"
            path.write_text("sample>=1  # supported\n")
            with self.assertRaisesRegex(ValueError, "--resolve"):
                from_project(path.parent, [])
            output = SimpleNamespace(
                returncode=0, stderr="", stdout='lock-version="1.0"\npackages=[]'
            )
            with (
                patch("wheelbudget.inputs.shutil.which", return_value="/bin/uv"),
                patch("wheelbudget.inputs.subprocess.run", return_value=output) as run,
            ):
                from_project(path.parent, [], True)
                self.assertIn("--only-binary", run.call_args.args[0])
                self.assertEqual(run.call_args.kwargs["input"], "sample>=1\n")
                path.write_text("-r nested.txt\n")
                with self.assertRaisesRegex(ValueError, "line 1"):
                    from_project(path, [], True)
                self.assertEqual(run.call_count, 1)

    def test_marker_extras_unknown_and_portable_wheel(self):
        data = {
            "lock-version": "1.0",
            "extras": ["tools"],
            "default-groups": ["main"],
            "packages": [
                {"name": "missing", "sdist": {"url": "https://example.org/a.tar.gz"}},
                {"name": "ignored", "marker": "python_version < '1'"},
                {
                    "name": "extra",
                    "marker": "'tools' in extras",
                    "directory": {"path": "."},
                },
                {
                    "name": "sample",
                    "marker": "'main' in dependency_groups",
                    "wheels": [
                        {"url": "https://example.org/sample-1-cp29-cp29-win32.whl"},
                        {
                            "url": "https://example.org/sample-1-py3-none-any.whl",
                            "size": 12,
                        },
                    ],
                },
            ],
        }
        selection = read_pylock(data, Path.cwd(), "test", [])
        self.assertEqual(
            [s.name for s in selection.sources], ["sample-1-py3-none-any.whl"]
        )
        self.assertEqual([x["name"] for x in selection.unknown], ["missing"])
        self.assertEqual(
            len(read_pylock(data, Path.cwd(), "test", ["tools"]).unknown), 2
        )
        with self.assertRaisesRegex(ValueError, "not declared"):
            read_pylock(data, Path.cwd(), "test", ["other"])

    def test_incompatible_lock_and_colliding_pins(self):
        with self.assertRaisesRegex(ValueError, "requires-python"):
            read_pylock(
                {"lock-version": "1.0", "packages": [], "requires-python": "<1"},
                Path.cwd(),
                "test",
                [],
            )
        with self.assertRaisesRegex(ValueError, "multiple versions"):
            read_pylock(
                {"lock-version": "1.0", "packages": [{"name": "x"}, {"name": "X"}]},
                Path.cwd(),
                "test",
                [],
            )


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.c = Volume("c", "C", 90)
        self.d = Volume("d", "D", 600)
        self.e = Volume("e", "E", 15)

    def test_cold_cross_volume_and_staging(self):
        result = scenario(25, 100, self.c, self.d, self.e, False, False, 5)
        self.assertEqual([r["payload"] for r in result["volumes"]], [100, 100, 0])
        self.assertEqual([r["allowance"] for r in result["volumes"]], [105, 105, 30])
        self.assertEqual(
            [r["status"] for r in result["volumes"]], ["short", "fits", "tight"]
        )

    def test_link_fallback_and_copy(self):
        shared = scenario(20, 100, self.d, self.d, self.d, False, False, 0)["volumes"][
            0
        ]
        self.assertEqual((shared["payload"], shared["allowance"]), (100, 220))
        copied = scenario(20, 100, self.d, self.d, self.d, False, True, 0)["volumes"][0]
        self.assertEqual((copied["payload"], copied["allowance"]), (200, 220))
        warm = scenario(20, 100, self.c, self.d, self.c, True, False, 0)["volumes"]
        self.assertEqual([r["payload"] for r in warm], [0, 100])

    def test_unknown_never_reported_as_fit_and_fixed_staging_stays(self):
        partial = report(
            "lock",
            [Measurement("w", 25, 40, 4, 2)],
            [{"name": "x", "reason": "source"}],
            self.c,
            self.d,
            self.e,
            fixed_staging=True,
            warm=False,
            copy=False,
            reserve=5,
        )
        self.assertEqual(partial["status"], "incomplete")
        self.assertIn(
            "E",
            [r["volume"] for r in partial["scenarios"]["relocated-cold"]["volumes"]],
        )
        self.assertEqual(
            volume_for(Path.cwd()).key,
            volume_for(Path.cwd() / "nonexistent" / "child").key,
        )


class OutputTests(unittest.TestCase):
    def test_cli_and_html_embeds_only_inert_data(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["--demo", "--json"]), 0)
        self.assertEqual(json.loads(out.getvalue())["status"], "short")
        data = demo_report(False, False, 0)
        data["title"] = "</script><img src=x>"
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "demo.html"
            write_html(file, data)
            page = file.read_text(encoding="utf-8")
            self.assertNotIn(data["title"], page)
            blob = re.search(
                r'<script type="application/json" id="report">(.*?)</script>', page
            ).group(1)
            self.assertEqual(json.loads(blob)["title"], data["title"])
            write_html(file, data)
            file.write_text("unrelated")
            with self.assertRaisesRegex(ValueError, "unrelated"):
                write_html(file, data)


if __name__ == "__main__":
    unittest.main()
