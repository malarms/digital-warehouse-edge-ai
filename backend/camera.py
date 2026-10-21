"""
camera.py — Cross-platform camera initialization.

Replaces Windows-only cv2.CAP_DSHOW with backend selection
that works on Linux/V4L2 (Jetson), macOS, and Windows.
"""

import sys
import logging

logger = logging.getLogger("warehouse.camera")


def open_camera(index: int = 0, buffer_size: int = 1):
    """
    Open a camera with cross-platform backend selection.

    On Linux/Jetson: tries CAP_V4L2 first, then CAP_ANY.
    On Windows: tries CAP_DSHOW first, then CAP_ANY.
    On macOS/other: uses CAP_ANY.

    Args:
        index: Camera index (0 for default, 1+ for additional cameras).
        buffer_size: Internal buffer size (1 = lowest latency).

    Returns:
        cv2.VideoCapture instance, or None if no camera could be opened.
    """
    import cv2

    if sys.platform.startswith('linux'):
        backends = [cv2.CAP_V4L2, cv2.CAP_ANY]
    elif sys.platform == 'win32':
        backends = [cv2.CAP_DSHOW, cv2.CAP_ANY]
    else:
        backends = [cv2.CAP_ANY]

    for backend in backends:
        cap = cv2.VideoCapture(index, backend)
        if cap.isOpened():
            cap.set(cv2.CAP_PROP_BUFFERSIZE, buffer_size)
            logger.info(f"Camera {index} opened with backend {backend}")
            return cap

    # Last resort: default
    cap = cv2.VideoCapture(index)
    if cap.isOpened():
        cap.set(cv2.CAP_PROP_BUFFERSIZE, buffer_size)
        logger.info(f"Camera {index} opened with default backend")
        return cap

    logger.error(f"Cannot open camera {index}")
    return None


def grab_frame(index: int = 0):
    """
    Open camera, flush buffer, return one frame, release.

    Returns:
        Frame as np.ndarray, or None if camera unavailable.
    """
    import cv2

    cap = open_camera(index)
    if cap is None:
        return None

    # Flush any startup frames
    for _ in range(8):
        cap.read()
    ret, frame = cap.read()
    cap.release()
    return frame if ret else None