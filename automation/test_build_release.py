import hashlib
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from automation.build_release import build_release, sha256_file, write_deterministic_zip


class ReleaseTests(unittest.TestCase):
    def test_large_assets_stream_in_sorted_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            asset = root / "large.bin"
            data = b"test" * 600_000
            asset.write_bytes(data)
            entries = [(asset, "b"), (asset, "a")]
            with patch.object(Path, "read_bytes", side_effect=AssertionError("whole file read")):
                self.assertEqual(sha256_file(asset), hashlib.sha256(data).hexdigest())
                write_deterministic_zip(entries, root / "first.zip")
                write_deterministic_zip(entries[::-1], root / "second.zip")
            self.assertEqual(sha256_file(root / "first.zip"), sha256_file(root / "second.zip"))
            with zipfile.ZipFile(root / "first.zip") as archive:
                self.assertEqual(archive.namelist(), ["a", "b"])
                self.assertEqual(archive.read("a"), data)
                self.assertEqual(archive.getinfo("a").create_system, 3)

    def test_release_checksums_only_cover_current_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = Path(__file__).resolve().parents[1]
            for name in ("templates", "components", "brand", "guidelines", "validation", "previews"):
                shutil.copytree(source / name, root / name)
            for name in ("README.md", "CHANGELOG.md", "ASSET_MANIFEST.json"):
                shutil.copy2(source / name, root / name)
            out = build_release(root, "V4.1.0")
            manifest = out / "SHA256SUMS.txt"
            expected = manifest.read_bytes()
            self.assertNotIn(b"\r", expected)
            self.assertEqual(len(expected.splitlines()), 6)
            (out / "stale.zip").touch()
            build_release(root, "V4.1.0")
            self.assertEqual(manifest.read_bytes(), expected)
