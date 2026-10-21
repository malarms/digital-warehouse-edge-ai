"""
state.py — Thread-safe shared state for the entire backend.
"""

import asyncio
import logging
import threading
import numpy as np
import time
from typing import Optional

logger = logging.getLogger("warehouse.state")

_state_lock = threading.Lock()

latest_inventory: dict = {}
alert_state:      dict = {}

# Latest reading from POST /sensor
# {"sensor_id": "1", "weight_kg": 0.35, "ir_blocked": False, "timestamp": "14:02:11"}
latest_sensor: dict = {}

# Docking point detection state
docking_detection: dict = {
    "class_name": None,
    "confidence": 0.0,
    "bbox": None,
    "timestamp": None,
    "has_item": False
}

# Shelf occupancy tracking (for finding available shelves)
shelf_occupancy: dict = {}

# Manual mode control state
manual_mode_enabled = False
inference_paused = False
manual_control_lock = threading.Lock()

# Auto-mode shelf assignment (class -> shelf mapping)
auto_shelf_assignment: dict[str, str] = {}

# Pending pick/place operation
pending_pick_place: dict | None = None  # {"class": str, "target_shelf": str, "mode": "manual"/"auto", "step": "pick"/"place"/"done"}

debug_frame: Optional[np.ndarray] = None
debug_lock  = threading.Lock()

main_loop: Optional[asyncio.AbstractEventLoop] = None
model      = None
warp_matrix: Optional[np.ndarray] = None
gantry_position = {"x": 0, "y": 0, "z": 0}


def get_inventory() -> dict:
    with _state_lock:
        return dict(latest_inventory)


def set_inventory(inv: dict) -> bool:
    global latest_inventory
    with _state_lock:
        changed = inv != latest_inventory
        if changed:
            latest_inventory = inv
    return changed


def get_alert_state(shelf: str) -> int:
    with _state_lock:
        return alert_state.get(shelf, -1)


def set_alert_state(shelf: str, count: int):
    with _state_lock:
        alert_state[shelf] = count


def set_sensor(data: dict):
    global latest_sensor
    with _state_lock:
        latest_sensor = data


def get_sensor() -> dict:
    with _state_lock:
        return dict(latest_sensor)


def set_gantry_position(x, y, z):
    gantry_position.update(x=x, y=y, z=z)


def set_manual_mode(enabled: bool) -> bool:
    """Enable or disable manual mode. When enabled, CV inference is paused."""
    global manual_mode_enabled, inference_paused
    with manual_control_lock:
        manual_mode_enabled = enabled
        inference_paused = enabled
    return manual_mode_enabled


def get_manual_mode() -> bool:
    """Get current manual mode state."""
    with manual_control_lock:
        return manual_mode_enabled


def is_inference_paused() -> bool:
    """Check if inference is paused due to manual mode."""
    with manual_control_lock:
        return inference_paused


def set_inference_paused(paused: bool):
    """Set inference pause state directly."""
    global inference_paused
    with manual_control_lock:
        inference_paused = paused


# Docking Point State

def set_docking_detection(class_name: str, confidence: float, bbox: tuple):
    """Called when an item is detected at the docking point."""
    global docking_detection
    with _state_lock:
        docking_detection = {
            "class_name": class_name,
            "confidence": confidence,
            "bbox": bbox,
            "timestamp": time.time(),
            "has_item": True
        }


def clear_docking_detection():
    """Called when item is removed from docking point (moved to shelf)."""
    global docking_detection
    with _state_lock:
        docking_detection = {
            "class_name": None,
            "confidence": 0.0,
            "bbox": None,
            "timestamp": None,
            "has_item": False
        }


def get_docking_detection() -> dict:
    with _state_lock:
        return dict(docking_detection)


# Shelf Occupancy

def update_shelf_occupancy(shelf: str, total_items: int):
    """Update shelf occupancy count."""
    with _state_lock:
        shelf_occupancy[shelf] = total_items


def get_shelf_occupancy() -> dict:
    with _state_lock:
        return dict(shelf_occupancy)

def get_available_shelves() -> list[str]:
    """Return list of shelves that have space (less than MAX_ITEMS_PER_SHELF)."""
    from backend.config import MAX_ITEMS_PER_SHELF, SHELF_TO_SLOT
    with _state_lock:
        available = []
        for shelf in SHELF_TO_SLOT.keys():
            current = shelf_occupancy.get(shelf, 0)
            if current < MAX_ITEMS_PER_SHELF:
                available.append(shelf)
        return available

def is_shelf_available(shelf: str) -> bool:
    """Check if a specific shelf has space."""
    from backend.config import MAX_ITEMS_PER_SHELF
    with _state_lock:
        current = shelf_occupancy.get(shelf, 0)
        return current < MAX_ITEMS_PER_SHELF


# Auto-mode shelf assignment functions

def set_auto_assignment(class_name: str, shelf: str) -> bool:
    """Set auto-mode assignment for a class to a specific shelf."""
    from backend.config import SHELF_TO_SLOT
    with _state_lock:
        if shelf not in SHELF_TO_SLOT:
            return False
        auto_shelf_assignment[class_name] = shelf
        logger.info(f"set_auto_assignment: {class_name} -> {shelf}, all_assignments={dict(auto_shelf_assignment)}")
        return True


def get_auto_assignment(class_name: str) -> str | None:
    """Get the assigned shelf for a class in auto mode."""
    with _state_lock:
        result = auto_shelf_assignment.get(class_name)
        logger.debug(f"get_auto_assignment: class={class_name}, result={result}")
        return result


def get_all_auto_assignments() -> dict[str, str]:
    """Get all auto-mode assignments."""
    with _state_lock:
        return dict(auto_shelf_assignment)


def clear_auto_assignment(class_name: str):
    """Clear auto-mode assignment for a class."""
    with _state_lock:
        auto_shelf_assignment.pop(class_name, None)


# Pending pick/place operations

def set_pending_pick_place(class_name: str, target_shelf: str, mode: str, step: str = "pick"):
    """Set a pending pick/place operation."""
    with _state_lock:
        pending_pick_place = {
            "class": class_name,
            "target_shelf": target_shelf,
            "mode": mode,  # "manual" or "auto"
            "step": step   # "pick", "place", "done"
        }
    return pending_pick_place


def get_pending_pick_place() -> dict | None:
    """Get the current pending pick/place operation."""
    with _state_lock:
        if pending_pick_place is None:
            return None
        return dict(pending_pick_place)


def clear_pending_pick_place():
    """Clear the pending pick/place operation."""
    with _state_lock:
        global pending_pick_place
        pending_pick_place = None


def update_pending_step(step: str):
    """Update the step of the pending operation."""
    with _state_lock:
        global pending_pick_place
        if pending_pick_place:
            pending_pick_place["step"] = step


def get_gantry_busy() -> bool:
    """Return whether gantry is busy (has a pending operation)."""
    with _state_lock:
        return pending_pick_place is not None and pending_pick_place.get("step") != "done"