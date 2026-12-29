import hashlib
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from automation.build_release import build_release, sha256_file, write_deterministic_zip


class ReleaseTests(unittest.TestCase):
    def make_repository(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        root = Path(workspace.name)
        source = Path(__file__).resolve().parents[1]
        for name in ("templates", "components", "brand", "guidelines", "validation", "previews"):
            shutil.copytree(source / name, root / name)
        for name in ("README.md", "CHANGELOG.md", "ASSET_MANIFEST.json"):
            shutil.copy2(source / name, root / name)
        return root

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
        root = self.make_repository()
        out = build_release(root, "V4.1.0")
        manifest = out / "SHA256SUMS.txt"
        expected = manifest.read_bytes()
        self.assertNotIn(b"\r", expected)
        self.assertEqual(len(expected.splitlines()), 6)
        (out / "stale.zip").write_bytes(b"unrelated")
        build_release(root, "V4.1.0")
        self.assertEqual(manifest.read_bytes(), expected)
        self.assertEqual((out / "stale.zip").read_bytes(), b"unrelated")

    def test_missing_preview_preserves_previous_release(self):
        root = self.make_repository()
        out = build_release(root, "V4.1.0")
        previous = {p.name: sha256_file(p) for p in out.iterdir()}
        (root / "components/Sealien_RD_Components_V4.1.0.pptx").write_bytes(b"new asset")
        (root / "previews/layouts.png").unlink()

        with self.assertRaises(FileNotFoundError):
            build_release(root, "V4.1.0")

        self.assertEqual({p.name: sha256_file(p) for p in out.iterdir()}, previous)
        self.assertEqual(list(out.parent.iterdir()), [out])

    def test_archive_write_error_leaves_no_partial_first_release(self):
        root = self.make_repository()
        with patch.object(zipfile.ZipFile, "open", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                build_release(root, "V4.1.0")
        self.assertEqual(list((root / "dist").iterdir()), [])

    def test_zip_uses_the_same_copy_as_the_standalone_asset(self):
        root = self.make_repository()
        name = "Sealien_RD_Components_V4.1.0.pptx"
        asset = root / "components" / name
        original = asset.read_bytes()

        def modify_source_then_zip(entries, path):
            asset.write_bytes(b"newer version")
            write_deterministic_zip(entries, path)

        with patch("automation.build_release.write_deterministic_zip", modify_source_then_zip):
            out = build_release(root, "V4.1.0")
        self.assertEqual((out / name).read_bytes(), original)
        with zipfile.ZipFile(out / "Sealien_RD_AssetPack_V4.1.0.zip") as archive:
            self.assertEqual(archive.read("Sealien_RD_AssetPack_V4.1.0/02_components/" + name), original)

    def test_locked_checksum_file_rolls_back_updated_and_new_artifacts(self):
        root = self.make_repository()
        out = build_release(root, "V4.1.0")
        (out / "Sealien_RD_Master_V4.1.0.pptx").unlink()
        previous = {p.name: sha256_file(p) for p in out.iterdir()}
        (root / "components/Sealien_RD_Components_V4.1.0.pptx").write_bytes(b"new asset")
        replace = Path.replace

        def block_manifest(source, target):
            if target == out / "SHA256SUMS.txt":
                raise PermissionError("file in use")
            return replace(source, target)

        with patch.object(Path, "replace", block_manifest):
            with self.assertRaisesRegex(PermissionError, "file in use"):
                build_release(root, "V4.1.0")

        self.assertEqual({p.name: sha256_file(p) for p in out.iterdir()}, previous)
        self.assertEqual(list(out.parent.iterdir()), [out])
