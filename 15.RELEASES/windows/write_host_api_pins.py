"""Write host-api-pins.json from the Autodesk API DLLs installed on this computer.

Read-only: each DLL is hashed where it is; no Autodesk bytes are copied. Run it
on the CAD computer after an Autodesk update and commit the changed pins file,
which lets a build machine with no Autodesk programs pin the same host APIs.

Usage: python write_host_api_pins.py [PROGRAM_FILES] [OUTPUT]
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_update_offer as offer  # noqa: E402


def file_version(path) -> str:
    """The Windows file version resource of one DLL; nothing is loaded or run."""
    api = ctypes.WinDLL("version")
    size = api.GetFileVersionInfoSizeW(str(path), None)
    data = ctypes.create_string_buffer(size)
    block, length = ctypes.c_void_p(), ctypes.c_uint()
    if not (size and api.GetFileVersionInfoW(str(path), 0, size, data)
            and api.VerQueryValueW(data, "\\", ctypes.byref(block), ctypes.byref(length))):
        raise SystemExit(f"no file version: {path}")
    high, low = struct.unpack_from("<II", ctypes.string_at(block, length.value), 8)
    return f"{high >> 16}.{high & 0xFFFF}.{low >> 16}.{low & 0xFFFF}"


def host_api_pins(program_files) -> dict:
    pins = {"schema": offer.HOST_PINS_SCHEMA}
    for host, years in offer.STABLE_HOST_YEARS.items():
        product, names = offer.HOST_SDK_FILES[host]
        pins[host] = {}
        for year in years:
            folder = Path(program_files) / "Autodesk" / f"{product} {year}"
            rows = {}
            for name in names:
                data = (folder / name).read_bytes()  # a missing year stops the whole write
                rows[name] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                              "file_version": file_version(folder / name)}
            pins[host][str(year)] = rows
    return pins


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    program_files = argv[0] if argv else os.environ["ProgramFiles"]
    output = Path(argv[1]) if len(argv) > 1 else Path(__file__).with_name("host-api-pins.json")
    output.write_bytes((json.dumps(host_api_pins(program_files), indent=2) + "\n").encode("utf-8"))
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
