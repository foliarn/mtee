# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification of the one-folder Windows distribution.

The build produces dist/MTEE/: MTEE.exe beside an _internal folder that holds the
QML resources, the native runtimes and the Python libraries. Nothing is unpacked
at run time; PyInstaller sets sys._MEIPASS to _internal. The installer
(packaging/mtee.iss) copies this folder. Set MTEE_BUILD_CONSOLE to 1 for a
diagnostic build that keeps its console.
"""

import hashlib
import json
import os
import sys
from importlib.metadata import distribution
from importlib.util import find_spec
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

project_root = Path(SPECPATH).resolve().parent
package_dir = project_root / "src" / "mtee"
mpv_library = project_root / "vendor" / "mpv" / "libmpv-2.dll"
ffmpeg_manifest_path = project_root / "resources" / "native" / "ffmpeg" / "manifest.json"
if not ffmpeg_manifest_path.is_file():
    raise SystemExit(f"The FFmpeg manifest is missing: {ffmpeg_manifest_path}")
ffmpeg_manifest = json.loads(ffmpeg_manifest_path.read_text(encoding="utf-8"))
ffmpeg_bin = project_root / "vendor" / "ffmpeg" / "bin"
for entry in ffmpeg_manifest["binaries"]:
    source = ffmpeg_bin / entry["name"]
    if not source.is_file():
        raise SystemExit(
            f"The verified FFmpeg runtime is missing: {source}. "
            "Run scripts/fetch_ffmpeg.ps1 before building the Windows distribution."
        )
    if source.stat().st_size != entry["size_bytes"]:
        raise SystemExit(f"The FFmpeg runtime size does not match its manifest: {source}")
    if hashlib.sha256(source.read_bytes()).hexdigest() != entry["sha256"]:
        raise SystemExit(f"The FFmpeg runtime SHA-256 does not match its manifest: {source}")
ffmpeg_license = project_root / "vendor" / "ffmpeg" / "LICENSE.txt"
if not ffmpeg_license.is_file():
    raise SystemExit(f"The FFmpeg license text is missing: {ffmpeg_license}")
if ffmpeg_license.stat().st_size != ffmpeg_manifest["license"]["size_bytes"]:
    raise SystemExit(f"The FFmpeg license size does not match its manifest: {ffmpeg_license}")
if hashlib.sha256(ffmpeg_license.read_bytes()).hexdigest() != ffmpeg_manifest["license"]["sha256"]:
    raise SystemExit(f"The FFmpeg license SHA-256 does not match its manifest: {ffmpeg_license}")
if not mpv_library.is_file():
    raise SystemExit(
        f"The verified libmpv runtime is missing: {mpv_library}. "
        "Run scripts/fetch_mpv.ps1 before building the Windows distribution."
    )

datas = [
    (str(package_dir / "qml"), "mtee/qml"),
    (str(package_dir / "resources"), "mtee/resources"),
    (str(package_dir / "persistence" / "migrations"), "mtee/persistence/migrations"),
    (str(ffmpeg_license), "mtee/resources"),
    # MTEE's own licence travels with the program it covers.
    (str(project_root / "LICENSE"), "mtee/resources/licenses/mtee"),
]
# Keep the primary NumPy license, used by the tempo/key analysis, visible in the
# distributable next to FFmpeg's separately verified notice.
numpy_distribution = distribution("numpy")
numpy_license_relative = next(
    (
        entry
        for entry in numpy_distribution.files or ()
        if str(entry).replace("\\", "/").endswith("licenses/LICENSE.txt")
    ),
    None,
)
if numpy_license_relative is None:
    raise SystemExit("The NumPy license file is missing from its distribution.")
numpy_license = Path(numpy_distribution.locate_file(numpy_license_relative)).resolve()
if not numpy_license.is_file():
    raise SystemExit(f"The NumPy license file is unavailable: {numpy_license}")
datas.append((str(numpy_license), "mtee/resources/licenses/numpy"))
ffmpeg_binaries = [
    (str(ffmpeg_bin / entry["name"]), "mtee/native/ffmpeg/bin")
    for entry in ffmpeg_manifest["binaries"]
]

# Windows Runtime projections of the system media controls (pywinrt, Windows only). The
# application imports them lazily, inside the adapter, so they are listed explicitly.
# Not verified by a build: scripts/build_windows.ps1 has not been run for this step.
winrt_hidden_imports = [
    "winrt.runtime",
    "winrt.system",
    "winrt.windows.foundation",
    "winrt.windows.media",
    "winrt.windows.media.playback",
    "winrt.windows.storage",
    "winrt.windows.storage.streams",
]

# The standard library, for plugins (plan 123.7). A plugin imports standard modules that the core
# may never import itself, so every standard module is listed, except the GUI toolkit, the
# development tools and the test suites, which no plugin needs. Only packages are walked: they
# are told apart with find_spec, which imports nothing (importing a module such as antigravity
# would open a browser while the spec is read).
STDLIB_EXCLUDED = frozenset(
    {
        "tkinter",
        "turtle",
        "turtledemo",
        "idlelib",
        "test",
        "lib2to3",
        "ensurepip",
        "venv",
        "pydoc_data",
        "distutils",
        "msilib",
    }
)
_TEST_PARTS = frozenset({"test", "tests", "idle_test"})


def _is_test_module(name: str) -> bool:
    return any(part in _TEST_PARTS for part in name.split("."))


def _stdlib_hidden_imports() -> list[str]:
    names: list[str] = []
    for top in sorted(sys.stdlib_module_names):
        if top in STDLIB_EXCLUDED:
            continue
        spec = find_spec(top)
        if spec is None:  # a Unix-only module, such as fcntl or termios
            continue
        names.append(top)
        if spec.submodule_search_locations is not None:
            names.extend(collect_submodules(top, filter=lambda name: not _is_test_module(name)))
    return sorted({name for name in names if name.partition(".")[0] not in STDLIB_EXCLUDED})


# Modules that MTEE does not use at this step. QtMultimedia is deliberately
# absent: the playback of the next step uses libmpv, not the Qt player.
excludes = [
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebChannel",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtBluetooth",
    "PySide6.QtSerialPort",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "tkinter",
    "pytest",
]

keep_console = os.environ.get("MTEE_BUILD_CONSOLE", "0") == "1"

analysis = Analysis(
    [str(package_dir / "__main__.py")],
    pathex=[str(project_root / "src")],
    binaries=[(str(mpv_library), "mtee/native/mpv"), *ffmpeg_binaries],
    datas=datas,
    hiddenimports=["mtee.app", *winrt_hidden_imports, *_stdlib_hidden_imports()],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(analysis.pure)

exe = EXE(
    pyz,
    analysis.scripts,
    exclude_binaries=True,
    name="MTEE",
    icon=str(project_root / "src" / "mtee" / "resources" / "brand" / "mtee-icon.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=keep_console,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    analysis.binaries,
    analysis.datas,
    name="MTEE",
    strip=False,
    upx=False,
)
