"""Tests for scripts/archive.sh and its callers."""

import io
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ARCHIVE_SH = os.path.join(HERE, "archive.sh")
BASH = shutil.which("bash") or "bash"
MKDIR = shutil.which("mkdir")
UNZIP = shutil.which("unzip")


def run_extract(archive, dest, env=None):
    """Source scripts/archive.sh and run extract_archive ARCHIVE DEST."""
    return subprocess.run(
        [
            BASH,
            "-euo",
            "pipefail",
            "-c",
            'source "$1" && extract_archive "$2" "$3"',
            "_",
            ARCHIVE_SH,
            archive,
            dest,
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=env,
    )


def make_zip(path, entries):
    """Write a zip file at path from [(arcname, data, is_symlink), ...]."""
    with zipfile.ZipFile(path, "w") as zf:
        for arcname, data, is_symlink in entries:
            info = zipfile.ZipInfo(arcname)
            if is_symlink:
                info.create_system = 3
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
            else:
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | 0o644) << 16
            zf.writestr(info, data)


def make_tar_gz(path, entries):
    """Write a gzipped tar archive at path from [(arcname, bytes), ...]."""
    with tarfile.open(path, "w:gz") as tf:
        for arcname, data in entries:
            info = tarfile.TarInfo(arcname)
            info.size = len(data)
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(data))


def restricted_bin(directory, tools):
    """Populate directory with symlinks to the requested host tools."""
    os.makedirs(directory, exist_ok=True)
    for name in tools:
        target = shutil.which(name)
        if not target:
            raise RuntimeError(f"missing host tool for test setup: {name}")
        os.symlink(target, os.path.join(directory, name))


def install_fake_cygpath(bin_dir):
    """Create a cygpath shim that round-trips paths through a W: drive prefix."""
    path = os.path.join(bin_dir, "cygpath")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(
            f"#!{sys.executable}\n"
            "import sys\n"
            "mode, raw = sys.argv[1], sys.argv[2]\n"
            "if mode == '-u':\n"
            "    if raw.startswith('W:'):\n"
            "        print(raw[2:].replace('\\\\', '/'))\n"
            "    else:\n"
            "        print(raw.replace('\\\\', '/'))\n"
            "elif mode == '-w':\n"
            "    print('W:' + raw.replace('/', '\\\\'))\n"
            "else:\n"
            "    sys.exit(2)\n"
        )
    os.chmod(path, 0o755)


def install_fake_windows_tar(winroot, args_log):
    """Create <winroot>/System32/tar.exe that logs args and extracts a .zip."""
    system32 = os.path.join(winroot, "System32")
    os.makedirs(system32, exist_ok=True)
    tar_exe = os.path.join(system32, "tar.exe")
    with open(tar_exe, "w", encoding="utf-8") as handle:
        handle.write(
            f"#!{sys.executable}\n"
            "import sys, zipfile\n"
            f"with open({args_log!r}, 'w', encoding='utf-8') as log:\n"
            "    log.write('\\n'.join(sys.argv[1:]) + '\\n')\n"
            "args = sys.argv[1:]\n"
            "assert len(args) == 4 and args[0] == '-xf' and args[2] == '-C', args\n"
            "def to_posix(p):\n"
            "    return p[2:].replace('\\\\', '/') if p.startswith('W:') else p\n"
            "with zipfile.ZipFile(to_posix(args[1])) as zf:\n"
            "    zf.extractall(to_posix(args[3]))\n"
        )
    os.chmod(tar_exe, 0o755)


class ArchiveExtraction(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nocturne-archive-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_extracts_tar_gz(self):
        archive = os.path.join(self.tmp, "bundle.tar.gz")
        dest = os.path.join(self.tmp, "out", "nested")
        make_tar_gz(archive, [("top/hello.txt", b"hello tar\n")])

        proc = run_extract(archive, dest)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(os.path.join(dest, "top", "hello.txt"), "rb") as handle:
            self.assertEqual(handle.read(), b"hello tar\n")

    def test_extracts_zip_with_unzip(self):
        if not UNZIP:
            self.skipTest("unzip is not installed on this host")
        archive = os.path.join(self.tmp, "bundle.zip")
        dest = os.path.join(self.tmp, "out")
        make_zip(archive, [("top/hello.txt", b"first\n", False)])

        proc = run_extract(archive, dest)
        self.assertEqual(proc.returncode, 0, proc.stderr)

        make_zip(archive, [("top/hello.txt", b"second\n", False)])
        proc = run_extract(archive, dest)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(os.path.join(dest, "top", "hello.txt"), "rb") as handle:
            self.assertEqual(handle.read(), b"second\n")

    def _run_windows_tar_fallback(self, root_env_var):
        self.assertIsNotNone(MKDIR, "mkdir missing from host PATH")
        bin_dir = os.path.join(self.tmp, "bin")
        restricted_bin(bin_dir, ["mkdir"])
        install_fake_cygpath(bin_dir)

        winroot = os.path.join(self.tmp, "winroot")
        args_log = os.path.join(self.tmp, "tar-args.txt")
        install_fake_windows_tar(winroot, args_log)

        archive = os.path.join(self.tmp, "bundle.zip")
        dest = os.path.join(self.tmp, "out")
        make_zip(archive, [("top/hello.txt", b"from bsdtar\n", False)])

        env = {"PATH": bin_dir, root_env_var: "W:" + winroot.replace("/", "\\")}
        proc = run_extract(archive, dest, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(os.path.join(dest, "top", "hello.txt"), "rb") as handle:
            self.assertEqual(handle.read(), b"from bsdtar\n")
        with open(args_log, encoding="utf-8") as handle:
            recorded = handle.read().splitlines()
        self.assertEqual(
            recorded,
            [
                "-xf",
                "W:" + archive.replace("/", "\\"),
                "-C",
                "W:" + dest.replace("/", "\\"),
            ],
        )

    def test_extracts_zip_with_windows_system32_tar_when_unzip_is_missing(self):
        self._run_windows_tar_fallback("SYSTEMROOT")

    def test_extracts_zip_with_mixed_case_systemroot(self):
        self._run_windows_tar_fallback("SystemRoot")

    def test_extracts_zip_with_python_fallback_when_unzip_and_tar_exe_are_missing(self):
        self.assertIsNotNone(MKDIR, "mkdir missing from host PATH")
        bin_dir = os.path.join(self.tmp, "bin")
        restricted_bin(bin_dir, ["mkdir", "python3"])

        archive = os.path.join(self.tmp, "bundle.zip")
        dest = os.path.join(self.tmp, "out")
        make_zip(archive, [("top/hello.txt", b"from python\n", False)])

        proc = run_extract(archive, dest, env={"PATH": bin_dir})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(os.path.join(dest, "top", "hello.txt"), "rb") as handle:
            self.assertEqual(handle.read(), b"from python\n")

    def test_python_fallback_refuses_symlinks_in_zip(self):
        self.assertIsNotNone(MKDIR, "mkdir missing from host PATH")
        bin_dir = os.path.join(self.tmp, "bin")
        restricted_bin(bin_dir, ["mkdir", "python3"])

        archive = os.path.join(self.tmp, "symlink.zip")
        dest = os.path.join(self.tmp, "out")
        make_zip(
            archive,
            [
                ("top/regular.txt", b"ok\n", False),
                ("top/escape", b"/etc/passwd", True),
            ],
        )

        proc = run_extract(archive, dest, env={"PATH": bin_dir})
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("symlink", proc.stderr)
        self.assertFalse(os.path.exists(os.path.join(dest, "top", "regular.txt")))
        self.assertFalse(os.path.lexists(os.path.join(dest, "top", "escape")))

    def test_fails_clearly_when_no_zip_tool_is_available(self):
        self.assertIsNotNone(MKDIR, "mkdir missing from host PATH")
        bin_dir = os.path.join(self.tmp, "bin")
        restricted_bin(bin_dir, ["mkdir"])

        archive = os.path.join(self.tmp, "bundle.zip")
        dest = os.path.join(self.tmp, "out")
        make_zip(archive, [("top/hello.txt", b"never\n", False)])

        proc = run_extract(archive, dest, env={"PATH": bin_dir})
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("no tool to extract", proc.stderr)

    def test_scripts_use_extract_archive_instead_of_unzip(self):
        for rel in ("scripts/package.sh", "scripts/fetch-lemonade.sh", "scripts/helpers-pin.sh"):
            with self.subTest(script=rel):
                with open(os.path.join(ROOT, rel), encoding="utf-8") as handle:
                    text = handle.read()
                self.assertIn("source scripts/archive.sh", text)
                self.assertIn("extract_archive ", text)
                non_comments = "\n".join(
                    line for line in text.splitlines() if not line.lstrip().startswith("#")
                )
                self.assertIsNone(re.search(r"\bunzip\b", non_comments))


if __name__ == "__main__":
    unittest.main()
