"""
DWG → DXF conversion support for the DXF Import plugin.

DWG is a proprietary binary CAD format, so it is not parsed directly: this
module converts a .dwg file to a temporary .dxf which the existing DxfReader
then parses like any other DXF file.

Converter lookup order:
  1. ODA File Converter (``ODAFileConverter.exe``), the free converter from
     the Open Design Alliance — best quality. Looked up via the
     ``DWG_ODA_CONVERTER`` env var, PATH, and the usual install folders.
  2. LibreDWG ``dwg2dxf`` — bundled under ``<plugin>/libredwg/`` (Windows)
     or found on PATH.

Public API:
    is_dwg(path) -> bool
    find_converter() -> tuple[str, str] | None   # (kind, exe path)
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


def _candidate_libredwg_paths():
    names = ("dwg2dxf.exe", "dwg2dxf") if os.name == "nt" else ("dwg2dxf",)
    for name in names:
        yield os.path.join(HERE, "libredwg", name)
    which = shutil.which("dwg2dxf")
    if which:
        yield which


def find_converter() -> tuple[str, str] | None:
    """Return ``(kind, exe_path)`` for the best available DWG→DXF converter.

    *kind* is ``"oda"`` or ``"libredwg"``; returns None when neither exists.
    """
    for path in _candidate_oda_paths():
        if path and os.path.isfile(path):
            return ("oda", path)
    for path in _candidate_libredwg_paths():
        if path and os.path.isfile(path):
            return ("libredwg", path)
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
    return out_path


def convert_dwg_to_dxf(
    dwg_path: str,
    out_dir: str | None = None,
    timeout_s: float = 180.0,
) -> str:
    """Convert *dwg_path* to DXF and return the converted .dxf path.

    Without *out_dir* the DXF is written into a fresh temp directory that is
    removed when the process exits.
    """
    if not os.path.isfile(dwg_path):
        raise DwgConversionError(f"找不到 DWG 文件：{dwg_path}")

    found = find_converter()
    if found is None:
        raise DwgConversionError(
            "未找到 DWG→DXF 转换器。可任选其一：\n"
            "  1) 安装免费的 ODA File Converter "
            "(https://www.opendesign.com/guestfiles/oda_file_converter)；\n"
            "  2) 把 LibreDWG 的 dwg2dxf.exe 放到插件目录的 libredwg\\ 子目录或系统 PATH 中；\n"
            "  3) 先把 DWG 另存为 DXF 再导入。"
        )

    kind, exe = found
    if out_dir is None:
        out_dir = tempfile.mkdtemp(prefix="kicad_dwg_import_")
        atexit.register(shutil.rmtree, out_dir, ignore_errors=True)
    else:
        os.makedirs(out_dir, exist_ok=True)

    if kind == "oda":
        return _convert_with_oda(exe, dwg_path, out_dir, timeout_s)
    return _convert_with_libredwg(exe, dwg_path, out_dir, timeout_s)
