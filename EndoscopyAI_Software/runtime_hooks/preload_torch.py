"""Load the PyTorch C++ runtime before the PyQt runtime hook changes DLL search order."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import sys


if os.name == "nt" and getattr(sys, "frozen", False):
    bundle_root = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    torch_lib = bundle_root / "torch" / "lib"
    if torch_lib.is_dir():
        os.add_dll_directory(str(torch_lib))
        c10 = torch_lib / "c10.dll"
        if c10.is_file():
            ctypes.WinDLL(str(c10))
