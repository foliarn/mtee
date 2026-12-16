"""Verify the pinned native payload of the one-folder Windows bundle."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
from typing import Any


def _manifest(path: Path) -> dict[str, Any]:
    """Read one pinned runtime manifest."""
    return json.loads(path.read_text(encoding="utf-8"))


def _verify_file(
    bundle_root: Path, relative_path: str, expected_size: int, expected_sha256: str
) -> None:
    """Check one file of the bundle against its pinned size and SHA-256."""
    target = bundle_root.joinpath(*PurePosixPath(relative_path).parts).resolve()
    if not target.is_relative_to(bundle_root.resolve()):
        raise RuntimeError(f"Unsafe bundle path: {relative_path}")
    if not target.is_file():
        raise RuntimeError(f"The bundle is missing {relative_path}.")
    payload = target.read_bytes()
    actual_hash = hashlib.sha256(payload).hexdigest()
    if len(payload) != expected_size or actual_hash != expected_sha256.lower():
        raise RuntimeError(
            f"Bundled file does not match its manifest: {relative_path} "
            f"(size={len(payload)}, sha256={actual_hash})."
        )


def verify(bundle_root: Path, ffmpeg_path: Path, mpv_path: Path) -> int:
    """Verify the QML entry point, the FFmpeg notice, libmpv and the FFmpeg runtime hashes."""
    ffmpeg_manifest = _manifest(ffmpeg_path)
    mpv_manifest = _manifest(mpv_path)

    if not (bundle_root / "mtee" / "qml" / "Main.qml").is_file():
        raise RuntimeError("The bundle is missing mtee/qml/Main.qml.")

    license_info = ffmpeg_manifest["license"]
    _verify_file(
        bundle_root,
        str(license_info["bundled_path"]),
        int(license_info["size_bytes"]),
        str(license_info["sha256"]),
    )

    library_info = mpv_manifest["library"]
    _verify_file(
        bundle_root,
        str(library_info["packaged_path"]),
        int(library_info["size_bytes"]),
        str(library_info["sha256"]),
    )

    for binary in ffmpeg_manifest["binaries"]:
        _verify_file(
            bundle_root,
            f"mtee/native/ffmpeg/bin/{binary['name']}",
            int(binary["size_bytes"]),
            str(binary["sha256"]),
        )

    print("Verified bundled QML, FFmpeg notice, libmpv, and FFmpeg runtime hashes.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--bundle-root",
        type=Path,
        required=True,
        help="The _internal folder of the one-folder build (dist/MTEE/_internal).",
    )
    parser.add_argument("--ffmpeg-manifest", type=Path, required=True)
    parser.add_argument("--mpv-manifest", type=Path, required=True)
    arguments = parser.parse_args()
    try:
        return verify(arguments.bundle_root, arguments.ffmpeg_manifest, arguments.mpv_manifest)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError) as error:
        parser.error(str(error))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
