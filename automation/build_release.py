"""Build deterministic Release assets, AssetPack ZIP, and SHA256SUMS.txt."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

FIXED_ZIP_TIME = (2026, 11, 25, 0, 0, 0)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_deterministic_zip(files: list[tuple[Path, str]], out_zip: Path) -> None:
    """Create a reproducible ZIP archive with normalized timestamps and permissions."""
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for src, arcname in sorted(files, key=lambda pair: pair[1]):
            info = zipfile.ZipInfo(filename=arcname, date_time=FIXED_ZIP_TIME)
            info.create_system = 3  # Use the same Unix attributes on every host.
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            info.file_size = src.stat().st_size
            with src.open("rb") as source, zf.open(info, "w") as target:
                shutil.copyfileobj(source, target, length=1024 * 1024)


def build_release(repo_root: Path, version: str) -> Path:
    dist = repo_root / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    out_dir = dist / version

    # Finish copies, ZIP compression and checksums before touching a release.
    # Keep staging on the same filesystem so each replacement is atomic.
    with tempfile.TemporaryDirectory(prefix=".release-", dir=dist) as tmp:
        staged = Path(tmp) / "assets"
        staged.mkdir()
        _build_assets(repo_root, version, staged)
        if not out_dir.exists():
            staged.replace(out_dir)
        else:
            _replace_assets(staged, out_dir)
    return out_dir


def _replace_assets(staged: Path, out_dir: Path) -> None:
    """Publish checksums last and restore earlier files if a target is locked."""
    # Use a separate directory so a failed rollback cannot erase the backups.
    previous = Path(tempfile.mkdtemp(prefix=".previous-", dir=out_dir.parent))
    published: list[Path] = []
    try:
        for asset in sorted(staged.iterdir(), key=lambda p: p.name == "SHA256SUMS.txt"):
            target = out_dir / asset.name
            backup = previous / asset.name
            if target.is_symlink():
                shutil.copy2(target, backup, follow_symlinks=False)
            elif target.is_file():
                try:
                    backup.hardlink_to(target)
                except OSError:
                    shutil.copy2(target, backup)
            asset.replace(target)
            published.append(target)
    except BaseException:
        try:
            for target in reversed(published):
                backup = previous / target.name
                if backup.exists() or backup.is_symlink():
                    backup.replace(target)
                else:
                    target.unlink(missing_ok=True)
        except OSError as error:
            raise RuntimeError(f"Release rollback incomplete. Backups: {previous}") from error
        shutil.rmtree(previous)
        raise
    shutil.rmtree(previous)


def _build_assets(repo_root: Path, version: str, out_dir: Path) -> None:
    release_files = [
        (repo_root / "templates" / "powerpoint" / f"Sealien_RD_Template_{version}.potx", "01_templates"),
        (repo_root / "templates" / "powerpoint" / f"Sealien_RD_Master_{version}.pptx", "01_templates"),
        (repo_root / "components" / f"Sealien_RD_Components_{version}.pptx", "02_components"),
        (repo_root / "brand" / "theme" / f"Sealien_RD_Theme_{version}.thmx", "03_brand"),
        (repo_root / "guidelines" / f"Sealien_RD_UserGuide_{version}.pdf", "04_guidelines"),
    ]

    zip_entries: list[tuple[Path, str]] = [
        (repo_root / "README.md", f"Sealien_RD_AssetPack_{version}/README.md"),
        (repo_root / "CHANGELOG.md", f"Sealien_RD_AssetPack_{version}/CHANGELOG.md"),
        (repo_root / "ASSET_MANIFEST.json", f"Sealien_RD_AssetPack_{version}/ASSET_MANIFEST.json"),
        (repo_root / "brand" / "logos" / "sealien_logo.png", f"Sealien_RD_AssetPack_{version}/03_brand/sealien_logo.png"),
        (repo_root / "brand" / "backgrounds" / "original_brand_gradient.png", f"Sealien_RD_AssetPack_{version}/03_brand/original_brand_gradient.png"),
        (repo_root / "brand" / "colors.json", f"Sealien_RD_AssetPack_{version}/03_brand/colors.json"),
        (repo_root / "brand" / "typography.json", f"Sealien_RD_AssetPack_{version}/03_brand/typography.json"),
        (repo_root / "brand" / "theme" / "theme1.xml", f"Sealien_RD_AssetPack_{version}/03_brand/theme1.xml"),
        (repo_root / "brand" / "theme" / "color_scheme.xml", f"Sealien_RD_AssetPack_{version}/03_brand/color_scheme.xml"),
        (repo_root / "brand" / "theme" / "font_scheme.xml", f"Sealien_RD_AssetPack_{version}/03_brand/font_scheme.xml"),
        (repo_root / "validation" / "structural_validation.json", f"Sealien_RD_AssetPack_{version}/04_guidelines/structural_validation.json"),
        (repo_root / "previews" / "layouts.png", f"Sealien_RD_AssetPack_{version}/05_previews/layouts.png"),
        (repo_root / "previews" / "components.png", f"Sealien_RD_AssetPack_{version}/05_previews/components.png"),
    ]
    # Read each distributable only once from the source. The archive and
    # standalone copies must still match if an author saves during compression.
    artifacts = []
    for src, folder in release_files:
        if not src.is_file():
            raise FileNotFoundError(f"Required release artifact not found: {src}")
        copy = out_dir / src.name
        shutil.copy2(src, copy)
        artifacts.append(copy)
        zip_entries.append((copy, f"Sealien_RD_AssetPack_{version}/{folder}/{src.name}"))

    zip_path = out_dir / f"Sealien_RD_AssetPack_{version}.zip"
    write_deterministic_zip(zip_entries, zip_path)

    checksum_lines = []
    artifacts.append(zip_path)
    for artifact in sorted(artifacts, key=lambda path: path.name):
        checksum_lines.append(f"{sha256_file(artifact)}  {artifact.name}")
    (out_dir / "SHA256SUMS.txt").write_bytes(("\n".join(checksum_lines) + "\n").encode("utf-8"))


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description="Build release bundle and SHA256SUMS.txt.")
    parser.add_argument("--version", default="V4.1.0", help="Release version tag (default: V4.1.0).")
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Path to Sealien-RD-DesignSystem root.",
    )
    args = parser.parse_args()
    out_dir = build_release(args.repo_root, args.version)
    print(f"Built release artifacts in: {out_dir}")
    for p in sorted(out_dir.iterdir()):
        print(f"  {p.name:40s} {p.stat().st_size:>10d} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
