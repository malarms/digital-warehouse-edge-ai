"""
inventory.py — Inventory construction and payload conversion.

Responsibilities:
  - Build a blank inventory structure
  - Assign a detected object (cx, cy) to the correct shelf ROI
  - Convert internal inventory dict to the frontend slot payload
  - Find available shelves for docking point items
"""

import os
import json
import logging
from backend.config import (
    ROI_FILE,
    DEFAULT_REGIONS,
    SHELF_TO_SLOT,
    CLASS_NAMES,
    MAX_ITEMS_PER_SHELF,
)
import backend.state as state

logger = logging.getLogger("warehouse.inventory")


# ── ROI loader ────────────────────────────────────────────────────────────

def load_shelf_regions() -> dict[str, tuple[int, int, int, int]]:
    """
    Load shelf ROIs from shelf_rois.json.
    Falls back to DEFAULT_REGIONS when the file is absent.
    """
    if os.path.exists(ROI_FILE):
        with open(ROI_FILE) as f:
            raw: dict = json.load(f)
        regions = {k: tuple(v) for k, v in raw.items()}
        logger.info(f"Loaded {len(regions)} ROIs from {ROI_FILE}: {sorted(regions)}")
        return regions

    logger.warning(f"{ROI_FILE} not found — using hard-coded default ROIs.")
    return dict(DEFAULT_REGIONS)


# Loaded once at import time; refreshed via reload_regions() if needed
SHELF_REGIONS: dict[str, tuple[int, int, int, int]] = load_shelf_regions()


def reload_regions():
    """Hot-reload ROIs without restarting the server."""
    global SHELF_REGIONS
    SHELF_REGIONS = load_shelf_regions()


# ── Blank inventory ──────────────────────────────────────────────────────

def blank_inventory() -> dict:
    """Return a zero-filled inventory for all known shelves and classes.
    Uses SHELF_TO_SLOT (which has all shelves A-F) instead of SHELF_REGIONS
    (which is loaded from shelf_rois.json and may only have shelf A).
    """
    return {
        shelf: {cls: 0 for cls in CLASS_NAMES.values()}
        for shelf in SHELF_TO_SLOT.keys()
    }


# ── Shelf assignment ─────────────────────────────────────────────────────

def shelf_for_point(cx: float, cy: float) -> str | None:
    """
    Return the shelf label whose ROI contains (cx, cy), or None.
    If multiple ROIs overlap, the first match wins (dict insertion order).
    """
    for shelf, (sx1, sy1, sx2, sy2) in SHELF_REGIONS.items():
        if sx1 <= cx <= sx2 and sy1 <= cy <= sy2:
            return shelf
    return None


# ── Docking Point: Find Available Shelf ──────────────────────────────────

def get_shelf_item_count(shelf: str, inventory: dict) -> int:
    """Get total item count for a specific shelf."""
    if shelf not in inventory:
        return 0
    return sum(inventory[shelf].values())


def find_available_shelf(inventory: dict, shelves_to_check: list[str] | None = None) -> str | None:
    """
    Find the first shelf with available space (less than MAX_ITEMS_PER_SHELF).
    Returns shelf label or None if all shelves are full.

    Args:
        inventory: Current inventory dictionary
        shelves_to_check: Optional list of shelf labels to check in order.
                         If None, checks all shelves in SHELF_TO_SLOT order.
    """
    shelves = shelves_to_check if shelves_to_check is not None else SHELF_TO_SLOT.keys()
    for shelf in shelves:
        if shelf not in SHELF_TO_SLOT:
            continue
        current_count = get_shelf_item_count(shelf, inventory)
        if current_count < MAX_ITEMS_PER_SHELF:
            return shelf
    return None


def assign_to_shelf(inventory: dict, shelf: str, class_name: str, force: bool = False) -> bool:
    """
    Add one item of class_name to the specified shelf.
    Returns True if successful, False if shelf is full or invalid.

    Args:
        inventory: Current inventory dictionary
        shelf: Shelf label
        class_name: Class name to assign
        force: If True, bypass capacity check (for frontend-assigned shelves)
    """
    if shelf not in inventory:
        logger.warning(f"Shelf {shelf} not in inventory")
        return False

    current_count = get_shelf_item_count(shelf, inventory)
    if not force and current_count >= MAX_ITEMS_PER_SHELF:
        logger.warning(f"Shelf {shelf} is full ({current_count}/{MAX_ITEMS_PER_SHELF})")
        return False

    if class_name not in inventory[shelf]:
        logger.warning(f"Class {class_name} not in CLASS_NAMES")
        return False

    inventory[shelf][class_name] += 1
    logger.info(f"Assigned {class_name} to shelf {shelf} (now {current_count + 1}/{MAX_ITEMS_PER_SHELF})")
    return True


def assign_to_shelf_based_on_frontend(inventory: dict, class_name: str) -> str | None:
    """
    Assign an item to a shelf based on frontend assignments ONLY.
    Returns the shelf label where item was placed, or None if no assignment exists.
    """
    # Get the assigned shelf from the frontend - this is the ONLY source of truth
    target_shelf = state.get_auto_assignment(class_name)
    logger.debug(f"assign_to_shelf_based_on_frontend: class={class_name}, target_shelf={target_shelf}")

    if target_shelf:
        # Use the assigned shelf - frontend assignment is absolute
        if assign_to_shelf(inventory, target_shelf, class_name, force=True):
            logger.info(f"Assigned {class_name} to assigned shelf {target_shelf}")
            return target_shelf
        else:
            logger.error(f"Assigned shelf {target_shelf} for {class_name} failed unexpectedly")

    # NO FALLBACK - if no frontend assignment, return None
    logger.warning(f"No frontend assignment for {class_name} - item will NOT be placed")
    return None


# ── Payload builder ──────────────────────────────────────────────────────

def build_payload(inventory: dict) -> list[dict]:
    """
    Convert:
        {"A": {"bottle": 2, "chips": 1, ...}, ...}
    To:
        [{"col": 0, "row": 0, "items": ["bottle", "bottle", "chips"]}, ...]

    Only shelves present in SHELF_TO_SLOT are included.
    All shelves including C are passed through — YOLO may update any shelf.
    Sensor messages are blocked from shelf C at the /sensor route level.
    """
    updates = []
    for shelf, counts in inventory.items():
        if shelf not in SHELF_TO_SLOT:
            continue
        col, row = SHELF_TO_SLOT[shelf]
        items: list[str] = []
        for cls_name, count in counts.items():
            items.extend([cls_name] * count)
        updates.append({"col": col, "row": row, "items": items})
    return updates


# ── Total count helper ──────────────────────────────────────────────────

def shelf_total(shelf_counts: dict) -> int:
    return sum(shelf_counts.values())
