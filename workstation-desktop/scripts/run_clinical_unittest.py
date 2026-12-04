"""Run unittest discovery with the isolated OpenCV loader compatibility flag."""

import sys
import unittest
from pathlib import Path


sys.OpenCV_REPLACE_SYS_PATH_0 = True
workspace_root = Path(__file__).resolve().parents[2]
if str(workspace_root) not in sys.path:
    sys.path.insert(0, str(workspace_root))

unittest.main(module=None)
