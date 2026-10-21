"""
inference.py — YOLO inference loop + frame annotation for Docking Point Detection.

Simple continuous loop:
1. Camera monitors docking point
2. Run YOLO inference on DOCKING_ROI
3. Determine majority class from detections
4. When item detected:
   - Assign to first available shelf (using "think all empty" logic)
   - Trigger gantry movement to that shelf
   - Clear docking detection
   - Repeat immediately
"""

import asyncio
import time
import logging
import sys
import threading
from collections import Counter

import cv2
import numpy as np

# Ensure logs appear in terminal
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s %(levelname)-8s %(name)s: %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)]
)

logger = logging.getLogger("warehouse.inference")

import backend.state as state
from backend.config import (
    CAMERA_INDEX,
    INFER_EVERY,
    IMGSZ,
    CONF,
    DASHBOARD_CONF,
    DOCKING_CONF,
    DEVICE,
    WARP_W,
    WARP_H,
    CLASS_NAMES,
    CLASS_COLORS,
    COLOR_ROI,
    COLOR_DOCKING,
    FONT,
    DOCKING_ROI,
    MAX_ITEMS_PER_SHELF,
    NUM_CLASSES,
)
from backend.paths import get_warp_path
from backend.camera import open_camera
from backend.inventory import (
    SHELF_REGIONS,
    blank_inventory,
    build_payload,
    shelf_total,
    find_available_shelf,
    assign_to_shelf,
    get_shelf_item_count,
    assign_to_shelf_based_on_frontend,
    load_shelf_regions as _load_shelf_regions,
)

# Override DOCKING_ROI to always match shelf A's ROI from loaded regions
# This ensures docking point aligns with shelf A regardless of warp/ROI changes
DOCKING_ROI = SHELF_REGIONS.get("A", (0, 0, 0, 0))
from backend.websocket import manager


def refresh_shelf_regions():
    """Refresh SHELF_REGIONS and DOCKING_ROI from inventory module.
    Call after inventory.reload_regions() to update inference references."""
    global SHELF_REGIONS, DOCKING_ROI
    SHELF_REGIONS = _load_shelf_regions()
    DOCKING_ROI = SHELF_REGIONS.get("A", (0, 0, 0, 0))
    logger.info(f"Refreshed shelf regions: {sorted(SHELF_REGIONS.keys())}, DOCKING_ROI: {DOCKING_ROI}")

try:
    from alerts import check_alert
    _ALERTS_AVAILABLE = True
except ImportError:
    _ALERTS_AVAILABLE = False

try:
    from logger import log_inventory
    _LOGGER_AVAILABLE = True
except ImportError:
    _LOGGER_AVAILABLE = False

logger = logging.getLogger("warehouse.inference")


# ── Warp helper ────────────────────────────────────────────────────────────

def _apply_warp(frame: np.ndarray) -> np.ndarray:
    if state.warp_matrix is not None:
        return cv2.warpPerspective(frame, state.warp_matrix, (WARP_W, WARP_H))
    return frame


# ── Latest-frame grabber ─────────────────────────────────────────────────
_latest_raw: np.ndarray | None = None
_raw_lock = threading.Lock()
_cam_ready = threading.Event()


def _camera_drain_loop(cap: cv2.VideoCapture):
    """Continuously read from camera and keep only the latest frame."""
    global _latest_raw
    logger.info("Camera drain thread started.")
    while True:
        ret, frame = cap.read()
        if not ret:
            time.sleep(0.01)
            continue
        with _raw_lock:
            _latest_raw = frame
        _cam_ready.set()


def _grab_latest() -> np.ndarray | None:
    """Return the most recent camera frame (never a buffered stale one)."""
    with _raw_lock:
        return _latest_raw.copy() if _latest_raw is not None else None


# ── Docking Point Helpers ──────────────────────────────────────────────────

def _crop_docking_roi(frame: np.ndarray) -> np.ndarray:
    """Crop the docking point ROI from the warped frame."""
    x1, y1, x2, y2 = DOCKING_ROI
    # Ensure coordinates are within frame bounds
    h, w = frame.shape[:2]
    x1 = max(0, min(x1, w))
    y1 = max(0, min(y1, h))
    x2 = max(0, min(x2, w))
    y2 = max(0, min(y2, h))
    if x2 <= x1 or y2 <= y1:
        return frame  # fallback to full frame if ROI invalid
    return frame[y1:y2, x1:x2]


def _get_majority_class(detections: list) -> tuple[str | None, float, tuple | None]:
    """
    Determine the majority class from detections in the docking ROI.
    Returns (class_name, avg_confidence, bbox_of_best_detection) or (None, 0, None)
    """
    if not detections:
        return None, 0.0, None

    # Count detections per class (only those above DOCKING_CONF)
    class_counts = Counter()
    class_confidences = {}
    class_best_bbox = {}

    for box in detections:
        cls_id = int(box.cls[0])
        conf_val = float(box.conf[0])

        if conf_val < DOCKING_CONF:
            continue

        # Direct mapping since model classes match our CLASS_NAMES
        if cls_id < NUM_CLASSES:
            cls_name = CLASS_NAMES[cls_id]
        else:
            cls_name = CLASS_NAMES[cls_id % NUM_CLASSES]

        class_counts[cls_name] += 1

        # Track highest confidence bbox for each class
        if cls_name not in class_confidences or conf_val > class_confidences[cls_name]:
            class_confidences[cls_name] = conf_val
            x1, y1, x2, y2 = [int(v) for v in box.xyxy[0]]
            class_best_bbox[cls_name] = (x1, y1, x2, y2)

    if not class_counts:
        return None, 0.0, None

    # Get majority class
    majority_class = class_counts.most_common(1)[0][0]
    avg_conf = class_confidences.get(majority_class, 0.0)
    best_bbox = class_best_bbox.get(majority_class)

    return majority_class, avg_conf, best_bbox


# ── Core inference ─────────────────────────────────────────────────────────

def run_inference(frame: np.ndarray) -> tuple[dict, np.ndarray]:
    """
    Run YOLO on the DOCKING_ROI of the frame.

    Returns:
        inventory: Updated inventory dict
        vis: Annotated frame for debug display
    """
    # Crop to docking ROI for inference
    docking_crop = _crop_docking_roi(frame)

    results = state.model.predict(
        source=docking_crop,
        imgsz=IMGSZ,
        conf=CONF,          # low conf so we can draw all boxes for debugging
        device=DEVICE,
        verbose=False,
    )

    inventory = blank_inventory()
    vis = frame.copy()

    # Draw shelf ROI outlines
    for shelf, (sx1, sy1, sx2, sy2) in SHELF_REGIONS.items():
        cv2.rectangle(vis, (sx1, sy1), (sx2, sy2), COLOR_ROI, 2)
        # Show item count on shelf
        count = state.get_inventory().get(shelf, {}).get("Washer", 0)
        cv2.putText(vis, f"{shelf} ({count}/{MAX_ITEMS_PER_SHELF})",
                    (sx1 + 3, sy1 + 14), FONT, 0.40, COLOR_ROI, 1)

    # Draw docking point ROI
    dx1, dy1, dx2, dy2 = DOCKING_ROI
    cv2.rectangle(vis, (dx1, dy1), (dx2, dy2), COLOR_DOCKING, 2)
    cv2.putText(vis, "DOCKING", (dx1 + 3, dy1 + 14), FONT, 0.50, COLOR_DOCKING, 1)

    # Process detections in docking ROI
    detections = list(results[0].boxes)

    # Draw ALL detections on debug frame (in docking ROI coordinates)
    for box in detections:
        x1, y1, x2, y2 = [int(v) for v in box.xyxy[0]]
        cls_id = int(box.cls[0])
        conf_val = float(box.conf[0])

        if cls_id < NUM_CLASSES:
            cls_name = CLASS_NAMES[cls_id]
        else:
            cls_name = CLASS_NAMES[cls_id % NUM_CLASSES]
        color = CLASS_COLORS.get(cls_name, (255, 255, 255))

        cx = (x1 + x2) / 2
        cy = (y1 + y2) / 2

        # Draw ALL detections (even low-conf ones)
        draw_color = color if conf_val >= DOCKING_CONF else tuple(c // 3 for c in color)
        cv2.rectangle(vis, (dx1 + x1, dy1 + y1), (dx1 + x2, dy1 + y2), draw_color, 2)
        label = f"{cls_name} {conf_val:.2f}"
        if conf_val < DOCKING_CONF:
            label += " [filtered]"
        cv2.putText(vis, label, (dx1 + x1, max(dy1 + y1 - 5, 12)), FONT, 0.38, draw_color, 1)
        cv2.circle(vis, (int(dx1 + cx), int(dy1 + cy)), 4, draw_color, -1)

    # Determine majority class in docking point
    majority_class, majority_conf, majority_bbox = _get_majority_class(detections)

    docking_has_item = majority_class is not None

    if docking_has_item:
        # Update docking detection state
        # Convert bbox back to full frame coordinates
        if majority_bbox:
            bx1, by1, bx2, by2 = majority_bbox
            full_bbox = (dx1 + bx1, dy1 + by1, dx1 + bx2, dy1 + by2)
        else:
            full_bbox = None
        state.set_docking_detection(majority_class, majority_conf, full_bbox)
        logger.info(f"DOCKING DETECTED: {majority_class} ({majority_conf:.2f})")

        # Get current inventory for assignment
        current_inventory = blank_inventory()

        # Check if manual mode is enabled
        is_manual = state.get_manual_mode()

        # Check for pending operations
        pending = state.get_pending_pick_place()
        if pending and pending["step"] != "done":
            # There's already a pending operation, don't start a new one
            logger.debug(f"Pending operation: {pending}")
            return current_inventory, vis

        # Determine target shelf based on mode
        if is_manual:
            # Manual mode: Show item on docking, wait for user to click shelf
            # Set pending pick/place operation
            state.set_pending_pick_place(majority_class, "", "manual", "pick")
            logger.info(f"MANUAL MODE: {majority_class} detected at docking, waiting for shelf selection")

            # Broadcast pick command to move gantry to docking
            loop = state.main_loop
            if loop and loop.is_running():
                asyncio.run_coroutine_threadsafe(
                    manager.broadcast({
                        "type": "gantry_goto",
                        "shelf": "docking",
                        "sequence_num": "1",
                        "action": "pick"
                    }),
                    loop
                )
                logger.info(f"MANUAL: Gantry moving to docking (seq 1) to pick up {majority_class}")
            else:
                logger.warning("Cannot send gantry command: main_loop not available")

            # Don't clear docking detection - wait for user to click shelf
        else:
            # Auto mode: Use assign_to_shelf_based_on_frontend which respects frontend assignments
            target_shelf = assign_to_shelf_based_on_frontend(current_inventory, majority_class)
            logger.debug(f"inference.py: class={majority_class}, target_shelf={target_shelf}")

            if target_shelf:
                # Map shelf to Arduino sequence number
                shelf_sequence_map = {"A": "2", "B": "3", "C": "4", "D": "5", "E": "6", "F": "7", "G": "8"}
                place_sequence = shelf_sequence_map.get(target_shelf, "2")

                # Set pending pick/place for auto mode
                state.set_pending_pick_place(majority_class, target_shelf, "auto", "pick")

                loop = state.main_loop
                logger.debug(f"Gantry broadcast: main_loop={loop}, running={loop.is_running() if loop else None}")
                if loop and loop.is_running():
                    # Step 1: Move to docking (seq 1) to pick up the item
                    asyncio.run_coroutine_threadsafe(
                        manager.broadcast({
                            "type": "gantry_goto",
                            "shelf": "docking",
                            "sequence_num": "1",
                            "action": "pick"
                        }),
                        loop
                    )
                    logger.info(f"AUTO: Gantry PICK: Moving to docking (seq 1) to pick up {majority_class}")

                    # Step 2: Move to target shelf to place
                    asyncio.run_coroutine_threadsafe(
                        manager.broadcast({
                            "type": "gantry_goto",
                            "shelf": target_shelf,
                            "sequence_num": place_sequence,
                            "action": "place"
                        }),
                        loop
                    )
                    logger.info(f"AUTO: Gantry PLACE: Moving to shelf {target_shelf} (seq {place_sequence}) to place {majority_class}")
                else:
                    logger.warning(f"Cannot send gantry command: main_loop={state.main_loop}, running={loop.is_running() if loop else False}")

                # Update shelf occupancy
                new_count = get_shelf_item_count(target_shelf, current_inventory)
                state.update_shelf_occupancy(target_shelf, new_count)

                # Clear docking detection
                state.clear_docking_detection()
            else:
                logger.warning(f"Docking detected {majority_class} but all storage shelves (B-G) are full!")

    # Per-shelf count overlay
    current_inventory = state.get_inventory()
    for shelf, (sx1, sy1, sx2, sy2) in SHELF_REGIONS.items():
        c = current_inventory.get(shelf, {cls: 0 for cls in CLASS_NAMES.values()})
        # Show all class counts
        class_strs = [f"{cls[:3]}:{c.get(cls, 0)}" for cls in CLASS_NAMES.values()]
        line1 = " ".join(class_strs[:4])
        line2 = " ".join(class_strs[4:]) if len(class_strs) > 4 else ""
        cv2.putText(vis, line1, (sx1 + 2, sy2 - 14), FONT, 0.25, COLOR_ROI, 1)
        if line2:
            cv2.putText(vis, line2, (sx1 + 2, sy2 - 4), FONT, 0.25, COLOR_ROI, 1)
        total = sum(c.values())
        cv2.putText(vis, f"tot:{total}", (sx1 + 2, sy2 - 4), FONT, 0.28, COLOR_ROI, 1)

    # HUD
    total = sum(shelf_total(c) for c in current_inventory.values())
    mode = "WARPED" if state.warp_matrix is not None else "RAW"
    clients = manager.client_count()
    docking_status = f"DOCK: {majority_class if majority_class else 'EMPTY'}"
    cv2.rectangle(vis, (0, 0), (520, 36), (0, 0, 0), -1)
    cv2.putText(
        vis,
        f"items:{total}  clients:{clients}  [{mode}]  {docking_status}  dash_conf:{DASHBOARD_CONF}",
        (6, 24), FONT, 0.42, (0, 255, 120), 1,
    )

    return current_inventory, vis


# ── Alert helper ───────────────────────────────────────────────────────────

def _fire_alerts(inventory: dict):
    if not _ALERTS_AVAILABLE:
        return
    for shelf, counts in inventory.items():
        total = shelf_total(counts)
        last = state.get_alert_state(shelf)
        if total != last:
            check_alert(shelf, total)
            state.set_alert_state(shelf, total)


# ── Inference loop ─────────────────────────────────────────────────────────

def inference_loop():
    # Open camera
    cap = open_camera(CAMERA_INDEX)
    if cap is None:
        logger.error(f"Cannot open camera {CAMERA_INDEX}. Inference loop aborted.")
        return

    # Minimise OpenCV's internal buffer to 1 frame — critical for low lag
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    # Flush any startup frames
    for _ in range(4):
        cap.read()

    # Start the camera drain thread
    drain_thread = threading.Thread(
        target=_camera_drain_loop, args=(cap,), daemon=True, name="cam-drain"
    )
    drain_thread.start()

    # Wait until at least one frame is available
    logger.info("Waiting for first camera frame...")
    _cam_ready.wait(timeout=5.0)

    # Ensure main_loop is set for WebSocket broadcasts
    if state.main_loop is None:
        try:
            state.main_loop = asyncio.get_running_loop()
            logger.info("Set main_loop for WebSocket broadcasts")
        except RuntimeError:
            pass

    logger.info("Inference loop started (Docking Point Mode).")

    while True:
        t0 = time.perf_counter()

        # Check if manual mode is enabled - pause inference if so
        if state.is_inference_paused():
            # Still grab frames for debug display but skip inference
            raw = _grab_latest()
            if raw is not None:
                frame = _apply_warp(raw)
                # Just update debug frame with a paused overlay
                with state.debug_lock:
                    placeholder = frame.copy()
                    cv2.rectangle(placeholder, (0,0), (placeholder.shape[1],40), (0,0,0), -1)
                    cv2.putText(placeholder, "MANUAL MODE - Inference Paused", (10,26), FONT, 0.8, (0,255,255), 2)
                    state.debug_frame = placeholder
            time.sleep(0.1)
            continue

        raw = _grab_latest()
        if raw is None:
            time.sleep(0.05)
            continue

        frame = _apply_warp(raw)
        inventory, annotated = run_inference(frame)

        # Non-blocking debug frame swap
        with state.debug_lock:
            state.debug_frame = annotated

        changed = state.set_inventory(inventory)
        if changed:
            payload = build_payload(inventory)

            loop = state.main_loop
            if loop and loop.is_running():
                asyncio.run_coroutine_threadsafe(
                    manager.broadcast({"type": "inventory", "slots": payload, "verification": {}}),
                    loop,
                )

            _fire_alerts(inventory)

            if _LOGGER_AVAILABLE:
                try:
                    log_inventory(inventory)
                except Exception as exc:
                    logger.error(f"Logger error: {exc}")

        # Sleep only the REMAINING time in the interval
        elapsed = time.perf_counter() - t0
        sleep_for = max(0.0, INFER_EVERY - elapsed)
        if sleep_for > 0:
            time.sleep(sleep_for)


def start_inference_thread() -> threading.Thread:
    t = threading.Thread(target=inference_loop, daemon=True, name="inference")
    t.start()
    logger.info("Inference thread launched (Docking Point Mode).")
    return t