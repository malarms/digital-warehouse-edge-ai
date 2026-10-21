"""
config.py — Single source of truth for all constants.

Uses best.pt model with 4 classes:
  Bolt, Nut, Screw, Washer
"""

from backend.paths import get_model_path, get_warp_path, get_roi_path, get_template_path

# ── Model ──────────────────────────────────────────────────────────────────
# Model path is resolved dynamically; prefer best.pt (primary)
# Use get_model_path(prefer_alt=True) for the alternate model
MODEL_PATH = str(get_model_path(prefer_alt=False))
IMGSZ          = 512
CONF           = 0.25   # detection threshold — all boxes drawn on debug window
DASHBOARD_CONF = 0.70   # minimum confidence to count into inventory + dashboard
DOCKING_CONF   = 0.50   # minimum confidence for docking point detection
DEVICE         = "cpu"  # swap to 0 for GPU

# ── Camera ─────────────────────────────────────────────────────────────────
CAMERA_INDEX = 0
INFER_EVERY  = 1.0      # seconds between inference passes

# ── Perspective warp ───────────────────────────────────────────────────────
WARP_W    = 500
WARP_H    = 400
WARP_FILE = str(get_warp_path())

# ── Shelf ROI ──────────────────────────────────────────────────────────────
ROI_FILE = str(get_roi_path())

DEFAULT_REGIONS: dict[str, tuple[int, int, int, int]] = {
    "A": (54, 0, 437, 365),
    "B": (144, 189, 244, 341),
    "C": (150, 21,  247, 172),
    "D": (268, 190, 368, 341),
    "E": (270, 23,  371, 172),
    "F": (390, 192, 490, 335),
    "G": (391, 22,  491, 171),
}

SHELF_TO_SLOT: dict[str, tuple[int, int]] = {
    "A": (0, 0),
    "B": (1, 0),
    "C": (1, 1),
    "D": (2, 0),
    "E": (2, 1),
    "F": (3, 0),
    "G": (3, 1),
}

# ── Docking Point ROI (camera fixed above docking point) ───────────────────
# Will be set dynamically to match shelf A's ROI from loaded regions
# This ensures docking point always aligns with shelf A regardless of warp
DOCKING_ROI: tuple[int, int, int, int] = (0, 0, 0, 0)  # Placeholder, will be overridden

# ── Class names from best.pt model (nc: 4) ─────────────────────────────────
CLASS_NAMES: dict[int, str] = {
    0: "Bolt",
    1: "Nut",
    2: "Screw",
    3: "Washer",
}

NUM_CLASSES = len(CLASS_NAMES)

# ── Class display colours (BGR for OpenCV) ─────────────────────────────────
CLASS_COLORS: dict[str, tuple[int, int, int]] = {
    "Bolt":     (0, 255, 136),   # Green
    "Nut":      (213, 145, 58),  # Amber
    "Screw":    (58, 123, 213),  # Blue
    "Washer":   (170, 187, 204), # Silver
}

COLOR_ROI = (0, 220, 220)
COLOR_DOCKING = (255, 0, 255)  # Magenta for docking point
FONT      = 0   # cv2.FONT_HERSHEY_SIMPLEX

# ── Shelf capacity ─────────────────────────────────────────────────────────
MAX_ITEMS_PER_SHELF = 1

# ── UI / Calibration constants (used by run.py) ─────────────────────────────
SHELF_LABELS = ["A", "B", "C", "D", "E", "F", "G"]
COLOR_ROI = (0, 220, 220)
COLOR_CORNER = (0, 255, 0)
COLOR_DRAW = (0, 100, 255)
