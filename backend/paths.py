"""
paths.py — Centralized path resolution for the project.

All paths are resolved relative to this file's directory (backend/),
so they work regardless of the working directory.
"""

from pathlib import Path

# Root of the project (parent of backend/)
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Model files
MODEL_DIR = PROJECT_ROOT
MODEL_BEST_PT = MODEL_DIR / "best.pt"
MODEL_BEST_ALT_PT = MODEL_DIR / "best (1) (1).pt"

# Configuration files
WARP_FILE = PROJECT_ROOT / "warp.npy"
ROI_FILE = PROJECT_ROOT / "shelf_rois.json"

# Templates
TEMPLATES_DIR = PROJECT_ROOT / "templates"
INDEX_HTML = TEMPLATES_DIR / "index.html"

# Logs / data
INVENTORY_LOG = PROJECT_ROOT / "inventory_log.xlsx"
SERVER_LOG = PROJECT_ROOT / "server.log"


def get_model_path(prefer_alt: bool = False) -> Path:
    """
    Return the model path to use.

    Args:
        prefer_alt: If True, prefer the alternate model (best (1) (1).pt).
                    If False (default), prefer best.pt.

    Returns:
        Path to the model file. Raises FileNotFoundError if neither exists.
    """
    if prefer_alt:
        primary, fallback = MODEL_BEST_ALT_PT, MODEL_BEST_PT
    else:
        primary, fallback = MODEL_BEST_PT, MODEL_BEST_ALT_PT

    if primary.exists():
        return primary
    if fallback.exists():
        return fallback
    raise FileNotFoundError(
        f"YOLO model not found. Checked: {primary} and {fallback}"
    )


def get_template_path() -> Path:
    """Return the index.html template path."""
    if INDEX_HTML.exists():
        return INDEX_HTML
    raise FileNotFoundError(f"Template not found: {INDEX_HTML}")


def get_warp_path() -> Path:
    """Return the warp matrix path."""
    return WARP_FILE


def get_roi_path() -> Path:
    """Return the ROI configuration path."""
    return ROI_FILE