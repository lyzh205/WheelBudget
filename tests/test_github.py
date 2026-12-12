import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request

from wheelbudget.github import from_github, minimal_project, repository
from wheelbudget.wheels import HTTPSRedirects, public_url


class GitHubInputTests(unittest.TestCase):
    def test_repository_links_and_external_registry_boundary(self):
        self.assertEqual(
            repository("https://github.com/example/demo.git/"), "example/demo"
        )
        self.assertIsNone(
            repository("https://github.com/example/demo/releases/download/v1/pkg.whl")
        )
        self.assertIsNone(repository("https://other.example/example/demo"))
        with self.assertRaises(ValueError):
            public_url("https://mirror.example/w.whl", True)
        with self.assertRaises(ValueError):
            HTTPSRedirects(True).redirect_request(
                Request("https://pypi.org/"),
                None,
                302,
                "redirect",
                {},
                "https://other.example/w.whl",
            )

    def test_manifest_snapshot_is_pinned_and_filters_non_registry_sources(self):
        sha = "1" * 40
        manifest = b"""lock-version="1.0"
[[packages]]
name="a"
wheels=[{url="https://files.pythonhosted.org/a-1-py3-none-any.whl",size=123}]
[[packages]]
name="b"
wheels=[{url="https://example.org/b-1-py3-none-any.whl"}]
[[packages]]
name="c"
wheels=[{path="c-1-py3-none-any.whl"}]
"""

        def fetch(url, limit, headers=None):
            if url.endswith("/commits/HEAD"):
                self.assertEqual(headers["Accept"], "application/vnd.github.sha")
                return sha.encode()
            self.assertIn("/" + sha + "/", url)
            return manifest

        with patch("wheelbudget.github.read_metadata", fetch):
            selected = from_github("example/demo", "HEAD", [], False)
        self.assertEqual(
            selected.revision_url, "https://github.com/example/demo/tree/" + sha
        )
        self.assertEqual(len(selected.sources), 1)
        self.assertTrue(selected.sources[0].public_registry)
        self.assertEqual(len(selected.unknown), 2)
        self.assertEqual(selected.root, Path.cwd())

    def test_frozen_export_adopts_only_project_identity(self):
        data = b'[project]\nname="Foo"\nrequires-python=">=3.11"\n[project.optional-dependencies]\nx=["a"]\n[tool.uv]\ncache-dir="/remote/config"\n'
        sanitized = minimal_project(data)
        self.assertIn('name = "foo"', sanitized)
        self.assertNotIn("cache-dir", sanitized)
        self.assertNotIn("/remote", sanitized)
