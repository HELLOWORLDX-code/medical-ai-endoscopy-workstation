"""Compatibility flags for the isolated clinical contract test runtime."""

import sys

# opencv-python's target-directory loader needs its extension path at index 0
# when the interpreter starts outside the target package directory.
sys.OpenCV_REPLACE_SYS_PATH_0 = True
