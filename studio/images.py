"""Use Python's Unicode filesystem API with OpenCV's in-memory codecs."""

from pathlib import Path

import cv2 as cv
import numpy as np


def imread(path, flags=cv.IMREAD_COLOR):
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    return cv.imdecode(np.frombuffer(data, np.uint8), flags) if data else None


def imwrite(path, image, params=()):
    path = Path(path)
    ok, data = cv.imencode(path.suffix, image, params)
    if not ok:
        return False
    try:
        path.write_bytes(data)
    except OSError:
        return False
    return True
