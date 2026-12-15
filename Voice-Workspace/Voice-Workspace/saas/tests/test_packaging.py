import fnmatch
import unittest
from pathlib import Path

import core

ROOT = core.ROOT


def docker_match(path, rule):
    """Docker's .dockerignore matching: * stays within one folder, ** spans folders."""
    if "**" in rule:
        return path.startswith(rule.split("**")[0])
    return len(path.split("/")) == len(rule.rstrip("/").split("/")) and fnmatch.fnmatch(path, rule.rstrip("/"))


class Packaging(unittest.TestCase):
    """The container image must carry every module and data folder the app needs."""

    def shipped(self, path):
        allowed = False
        for rule in (ROOT / ".dockerignore").read_text().split():
            negate = rule.startswith("!")
            if docker_match(path, rule.lstrip("!")):
                allowed = negate
        return allowed

    def test_every_app_module_and_data_file_is_in_the_image(self):
        needed = [p.name for p in ROOT.glob("*.py")] + ["schema.sql", "requirements.txt"]
        needed += [str(p.relative_to(ROOT)) for p in (ROOT / "solutions").rglob("*.json")]
        needed += [str(p.relative_to(ROOT)) for p in (ROOT / "static").rglob("*") if p.is_file()]
        missing = [n for n in needed if not self.shipped(n)]
        self.assertEqual(missing, [], "excluded by .dockerignore")
        dockerfile = (ROOT / "Dockerfile").read_text()
        for copy in ("COPY *.py schema.sql ./", "COPY solutions/ solutions/", "COPY static/ static/"):
            self.assertIn(copy, dockerfile)

    def test_tests_and_local_data_stay_out(self):
        for path in ("tests/test_pilot.py", "data/pilot.sqlite3", ".venv/bin/python"):
            self.assertFalse(self.shipped(path), path)
