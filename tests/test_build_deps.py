"""Сборка Bina.exe: библиотеки зрения входят в неё, а видеопамять определяется и при сломанном nvidia-smi."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import build_exe
import hardware

ROOT = Path(__file__).resolve().parents[1]


def packages(name: str) -> set:
    lines = (ROOT / name).read_text(encoding="utf-8").splitlines()
    return {re.split(r"[\s>=<#]", x.strip())[0].lower() for x in lines if x.strip() and not x.startswith("#")}


class BuildDepsTests(unittest.TestCase):
    def test_everything_from_main_requirements_is_built_in(self):
        self.assertEqual(packages("requirements.txt") - {"torch"} - packages("requirements-build.txt"), set())

    def test_missing_parts(self):
        d = Path(tempfile.mkdtemp())
        self.assertEqual(len(build_exe.missing_parts(d)), len(build_exe.OPTIONAL_PARTS))
        for name in build_exe.OPTIONAL_PARTS:
            (d / "_internal" / name).mkdir(parents=True)
        self.assertEqual(build_exe.missing_parts(d), [])


class VramTests(unittest.TestCase):
    def vram(self, out=None, error=None):
        done = subprocess.CompletedProcess([], 0, stdout=out)
        with patch.object(hardware.shutil, "which", lambda n: "nvidia-smi"), \
                patch.object(hardware.subprocess, "run", side_effect=error, return_value=done), \
                patch.object(hardware, "_vram_registry", lambda: 16.0):
            return hardware.vram_gb()

    def test_broken_nvidia_smi_falls_back_to_registry(self):
        self.assertEqual(self.vram("NVIDIA-SMI has failed because you do not have sufficient permissions.\n"), 16.0)
        self.assertEqual(self.vram(error=OSError()), 16.0)
        self.assertEqual(self.vram(error=subprocess.TimeoutExpired("nvidia-smi", 10)), 16.0)

    def test_working_nvidia_smi_wins(self):
        self.assertEqual(self.vram("8192\n"), 8.0)


if __name__ == "__main__":
    unittest.main()
