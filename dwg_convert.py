"""
DWG → DXF conversion support for the DXF Import plugin.

DWG is a proprietary binary CAD format, so it is not parsed directly: this
module converts a .dwg file to a temporary .dxf which the existing DxfReader
then parses like any other DXF file.

Converter lookup order (cross-platform first):
  1. ``ezdwg[dxf]`` — Rust core + Python API (MIT), with wheels for Windows
     x64, Linux x86_64/aarch64 and macOS x86_64/arm64. Installed via
     requirements.txt so all platforms work out of the box.
  2. ODA File Converter (``ODAFileConverter.exe``), the free converter from
     the Open Design Alliance — best quality for complex drawings. Looked up
     via ``DWG_ODA_CONVERTER`` env var, PATH, and the usual install folders.
  3. LibreDWG ``dwg2dxf`` — on PATH or optionally placed in
     ``<plugin>/libredwg/`` (no longer bundled with the plugin).

Public API:
    is_dwg(path) -> bool
    find_converter() -> tuple[str, str] | None   # (kind, version or exe path)
    convert_dwg_to_dxf(dwg_path, out_dir=None) -> str   # converted .dxf path
    DwgConversionError
"""

from __future__ import annotations

import atexit
import glob
import os
import shutil
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# DXF version written by ezdwg[dxf]; R2010 is well understood by DxfReader
# and supports LWPOLYLINE, SPLINE, MTEXT, DIMENSION and UTF-8 text.
EZDWG_DXF_VERSION = "R2010"


class DwgConversionError(RuntimeError):
    """Raised when a DWG file cannot be converted to DXF."""


# ── Input detection ──────────────────────────────────────────────

def is_dwg(path: str) -> bool:
    """Return True if *path* is (or looks like) a DWG file.

    Matches the .dwg extension or the binary DWG magic ("AC10xx" for
    R12..R2018, "AC1.x"/"AC2.x" for the old pre-R12 versions).
    """
    if os.path.splitext(path)[1].lower() == ".dwg":
        return True
    try:
        with open(path, "rb") as f:
            head = f.read(6)
    except OSError:
        return False
    return head.startswith((b"AC10", b"AC1.", b"AC2."))


# ── Converter discovery ──────────────────────────────────────────

def _ezdwg_version() -> str:
    try:
        from importlib.metadata import version
        return version("ezdwg")
    except Exception:
        return "ezdwg"


def _ezdwg_module():
    """Return the ``ezdwg`` module if ``ezdwg[dxf]`` is importable."""
    try:
        import ezdwg
        import ezdxf  # noqa: F401  (DXF writing backend for ezdwg)
    except ImportError:
        return None
    if not hasattr(ezdwg, "to_dxf"):
        return None
    return ezdwg


def _candidate_oda_paths():
    env = os.environ.get("DWG_ODA_CONVERTER") or os.environ.get("ODA_FILE_CONVERTER")
    if env:
        if os.path.isfile(env):
            yield env
        elif os.path.isdir(env):
            yield os.path.join(env, "ODAFileConverter.exe")

    which = shutil.which("ODAFileConverter") or shutil.which("ODAFileConverter.exe")
    if which:
        yield which

    for var in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(var)
        if not base:
            continue
        yield from glob.glob(
            os.path.join(base, "ODA", "ODAFileConverter*", "ODAFileConverter.exe")
        )
        yield from glob.glob(
            os.path.join(base, "ODA", "ODAFileConverter", "ODAFileConverter.exe")
        )
    for candidate in (
        "/usr/bin/ODAFileConverter",
        "/opt/ODA/ODAFileConverter/ODAFileConverter",
        "/Applications/ODAFileConverter.app/Contents/MacOS/ODAFileConverter",
    ):
        yield candidate


def _candidate_libredwg_paths():
    names = ("dwg2dxf.exe", "dwg2dxf") if os.name == "nt" else ("dwg2dxf",)
    for name in names:
        yield os.path.join(HERE, "libredwg", name)
    which = shutil.which("dwg2dxf")
    if which:
        yield which


def iter_converters():
    """Yield ``(kind, detail)`` for every available DWG→DXF converter, in order.

    *kind* is ``"ezdwg"``, ``"oda"`` or ``"libredwg"``; *detail* is the ezdwg
    version string for ``"ezdwg"`` and the executable path otherwise.
    """
    mod = _ezdwg_module()
    if mod is not None:
        yield ("ezdwg", _ezdwg_version())
    for path in _candidate_oda_paths():
        if path and os.path.isfile(path):
            yield ("oda", path)
    seen = set()
    for path in _candidate_libredwg_paths():
        if path and os.path.isfile(path) and path not in seen:
            seen.add(path)
            yield ("libredwg", path)


def find_converter() -> tuple[str, str] | None:
    """Return ``(kind, detail)`` for the best available DWG→DXF converter."""
    for item in iter_converters():
        return item
    return None


# ── Conversion ───────────────────────────────────────────────────

def _run(cmd: list[str], timeout_s: float) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=timeout_s,
        creationflags=_CREATE_NO_WINDOW,
    )


def _output_tail(proc: subprocess.CompletedProcess, limit: int = 800) -> str:
    text = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()
    return text[-limit:]


def _find_output(out_dir: str, stem: str) -> str | None:
    """Find the converter's .dxf output for *stem* in *out_dir* (any case)."""
    want = (stem + ".dxf").lower()
    for name in os.listdir(out_dir):
        path = os.path.join(out_dir, name)
        if name.lower() == want and os.path.isfile(path) and os.path.getsize(path) > 0:
            return path
    return None


def _validate_dxf(path: str) -> None:
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        raise DwgConversionError(f"转换器未生成有效的 DXF 文件：{path}")
    with open(path, "rb") as f:
        head = f.read(4096)
        f.seek(max(0, os.path.getsize(path) - 4096))
        tail = f.read(4096)
    if b"SECTION" not in head or b"EOF" not in tail:
        raise DwgConversionError(f"转换输出不是有效的 DXF 文件：{path}")


def _convert_with_ezdwg(dwg_path: str, out_path: str) -> str:
    """Convert using the pure-Python-callable ezdwg[dxf] backend."""
    import ezdwg

    result = ezdwg.to_dxf(dwg_path, out_path, dxf_version=EZDWG_DXF_VERSION)
    _validate_dxf(out_path)
    skipped = getattr(result, "skipped_by_type", None) if result is not None else None
    if skipped:
        print(f"[ezdwg] skipped entity types: {skipped}")
    return out_path


def _convert_with_oda(exe: str, dwg_path: str, work_dir: str, timeout_s: float) -> str:
    """ODA File Converter works on folders:
    ODAFileConverter <in_dir> <out_dir> <version> <type> <recurse> <audit> [<filter>]
    """
    in_dir = os.path.join(work_dir, "oda_in")
    out_dir = os.path.join(work_dir, "oda_out")
    os.makedirs(in_dir, exist_ok=True)
    os.makedirs(out_dir, exist_ok=True)
    name = os.path.basename(dwg_path)
    shutil.copyfile(dwg_path, os.path.join(in_dir, name))

    cmd = [exe, in_dir, out_dir, "ACAD2018", "DXF", "0", "1", "*.DWG"]
    proc = _run(cmd, timeout_s)
    out = _find_output(out_dir, os.path.splitext(name)[0])
    if out is None:
        raise DwgConversionError(
            f"ODA File Converter 未生成 DXF（返回码 {proc.returncode}）。\n{_output_tail(proc)}"
        )
    _validate_dxf(out)
    return out


def _convert_with_libredwg(exe: str, dwg_path: str, work_dir: str, timeout_s: float) -> str:
    stem = os.path.splitext(os.path.basename(dwg_path))[0]
    out_path = os.path.join(work_dir, stem + ".dxf")
    # --as r2000: R2000 DXF is fully understood by DxfReader (LWPOLYLINE etc.)
    cmd = [exe, "--as", "r2000", "-y", "-o", out_path, dwg_path]
    proc = _run(cmd, timeout_s)
    if proc.returncode != 0 or not os.path.isfile(out_path) or os.path.getsize(out_path) == 0:
        raise DwgConversionError(
            f"LibreDWG dwg2dxf 转换失败（返回码 {proc.returncode}）。\n{_output_tail(proc)}"
        )
    _validate_dxf(out_path)
    return out_path


def convert_dwg_to_dxf(
    dwg_path: str,
    out_dir: str | None = None,
    timeout_s: float = 180.0,
) -> str:
    """Convert *dwg_path* to DXF and return the converted .dxf path.

    Tries every available converter in order (ezdwg → ODA → LibreDWG) and
    falls back to the next one if a conversion fails.

    Without *out_dir* the DXF is written into a fresh temp directory that is
    removed when the process exits.
    """
    if not os.path.isfile(dwg_path):
        raise DwgConversionError(f"找不到 DWG 文件：{dwg_path}")

    converters = list(iter_converters())
    if not converters:
        raise DwgConversionError(
            "未找到 DWG→DXF 转换器。请安装插件依赖（含 ezdwg[dxf]）：\n"
            '  "<venv>\\Scripts\\python.exe" -m pip install "ezdwg[dxf]>=0.24.0"\n'
            "或安装免费的 ODA File Converter "
            "(https://www.opendesign.com/guestfiles/oda_file_converter)，\n"
            "或把 LibreDWG 的 dwg2dxf 放到系统 PATH / 插件的 libredwg\\ 目录；\n"
            "也可以先把 DWG 另存为 DXF 再导入。"
        )

    if out_dir is None:
        out_dir = tempfile.mkdtemp(prefix="kicad_dwg_import_")
        atexit.register(shutil.rmtree, out_dir, ignore_errors=True)
    else:
        os.makedirs(out_dir, exist_ok=True)

    stem = os.path.splitext(os.path.basename(dwg_path))[0]
    errors: list[str] = []
    for kind, detail in converters:
        try:
            if kind == "ezdwg":
                return _convert_with_ezdwg(dwg_path, os.path.join(out_dir, stem + ".dxf"))
            if kind == "oda":
                return _convert_with_oda(detail, dwg_path, out_dir, timeout_s)
            return _convert_with_libredwg(detail, dwg_path, out_dir, timeout_s)
        except Exception as exc:  # try the next converter
            errors.append(f"  - {kind} ({detail}): {exc}")

    raise DwgConversionError(
        "DWG 转换失败，已依次尝试以下方案：\n" + "\n".join(errors)
    )
