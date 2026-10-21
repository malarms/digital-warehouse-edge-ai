"""
app.py — FastAPI backend for Warehouse Digital Twin.

Handles WebSocket connections, GPIO/Arduino emulation, and UI endpoints.
"""

import logging
import sys
from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
import asyncio
import json
import time
import os

# Ensure logs appear in terminal
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s %(levelname)-8s %(name)s: %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)]
)

import backend.state as state
from backend.inference import start_inference_thread
from backend.websocket import manager
from backend.config import MODEL_PATH
from backend.serial_ctrl import init_serial_controller, shutdown_serial_controller, get_serial_controller, KEY_MAP_DOWN, KEY_MAP_UP

# Setup logger
logger = logging.getLogger("warehouse.app")

# Load YOLO model on startup
from ultralytics import YOLO
state.model = YOLO(MODEL_PATH)


# ── Application Lifecycle ──────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    logger.info("Application startup...")

    # Set the main event loop for the inference thread to use
    try:
        state.main_loop = asyncio.get_running_loop()
    except RuntimeError:
        pass  # No running loop yet, will be set on first request

    # Start serial controller (dry-run by default; set SERIAL_DRY_RUN=false for hardware)
    serial_dry_run = os.getenv("SERIAL_DRY_RUN", "true").lower() != "false"
    serial_port = os.getenv("SERIAL_PORT", "/dev/ttyACM0")
    serial_baud = int(os.getenv("SERIAL_BAUD", "115200"))
    await init_serial_controller(port=serial_port, baud=serial_baud, dry_run=serial_dry_run)

    yield

    # Shutdown
    logger.info("Application shutdown...")
    await shutdown_serial_controller()


app = FastAPI(lifespan=lifespan)

# ── CORS ──────────────────────────────────────────────────────────────────
# Remove CORSMiddleware entirely - it breaks WebSocket upgrades
# WebSocket CORS is handled manually in the websocket endpoint

# ── Background inference thread ───────────────────────────────────────────
inference_thread = start_inference_thread()

# Set the main event loop for the inference thread to use
try:
    state.main_loop = asyncio.get_running_loop()
except RuntimeError:
    pass  # No running loop yet, will be set on first request


# ── WebSocket endpoint ────────────────────────────────────────────────────
@app.websocket("/ws")
@app.websocket("/w")
async def websocket_endpoint(websocket: WebSocket):
    # Allow all origins for WebSocket connections
    origin = websocket.headers.get("origin", "")
    logger.debug(f"WebSocket connection from origin: {origin}")
    # Disable origin validation - force allow all origins
    # Modify the scope headers to allow all origins
    headers = list(websocket.scope.get("headers", []))
    headers = [(k, v) for k, v in headers if k != b"origin"]
    headers.append((b"origin", b"*"))
    websocket.scope["headers"] = headers
    await websocket.accept()
    await manager.connect(websocket)
    try:
        while True:
            data = await websocket.receive_text()
            if not data or data.strip() == "":
                continue  # Skip empty messages

            try:
                msg = json.loads(data)
            except json.JSONDecodeError as e:
                logger.warning(f"Invalid JSON from WebSocket: {e}")
                continue

            mtype = msg.get("type")
            serial_ctrl = get_serial_controller()

            if mtype == "gantry_goto":
                shelf = msg.get("shelf")
                action = msg.get("action")
                if action == "set_assignment":
                    class_name = msg.get("class")
                    if class_name and shelf:
                        success = state.set_auto_assignment(class_name, shelf)
                        await manager.broadcast({
                            "type": "assignment_set",
                            "class": class_name,
                            "shelf": shelf,
                            "success": success
                        })
                        logger.info(f"Auto-assignment set: {class_name} -> {shelf} (success={success})")
                    else:
                        logger.warning(f"Invalid assignment: class={class_name}, shelf={shelf}")
                elif shelf:
                    # Send to serial controller (replaces old bridge broadcast)
                    if serial_ctrl and serial_ctrl.is_connected():
                        serial_ctrl.send_shelf_cmd(shelf)
                    # Still broadcast for frontend visualization
                    await manager.broadcast({"type": "gantry_goto", "shelf": shelf})

            elif mtype == "gantry_stop" or mtype in ("stop", "abort", "gantry_abort", "estop"):
                if serial_ctrl and serial_ctrl.is_connected():
                    serial_ctrl.emergency_stop(source=f"ws:{mtype}")

            elif mtype == "pick_place_complete":
                # Reset pick-place cycle when operation finishes
                state.set_pick_place_in_progress(False, None)
                # Reset gantry busy flag so CV can detect next item
                state.set_gantry_busy(False)
                logger.info("Pick-place cycle completed, reset flags")

            elif mtype == "sensor":
                # Handle sensor messages from ESP32
                await manager.broadcast(msg)

            elif mtype == "gantry_key":
                # Forward manual control keys (WASD/arrows) to the serial controller
                key = msg.get("key")
                pressed = msg.get("pressed")
                logger.info(f"Gantry key: {key} {'pressed' if pressed else 'released'}")
                if serial_ctrl and serial_ctrl.is_connected():
                    key_map = KEY_MAP_DOWN if pressed else KEY_MAP_UP
                    mapped = key_map.get(str(key).lower())
                    if mapped:
                        serial_ctrl.send_key(mapped)

            elif mtype == "gantry_status":
                # Handle gantry status updates from the bridge/Arduino
                # Broadcast to all connected clients for visualization
                await manager.broadcast(msg)

            elif mtype == "gantry_home":
                if serial_ctrl and serial_ctrl.is_connected():
                    serial_ctrl.send_key('z')  # Home key

            elif mtype == "gantry_speed":
                if serial_ctrl and serial_ctrl.is_connected():
                    delta = msg.get("delta", 0)
                    if delta > 0:
                        serial_ctrl.send_key('+')
                    elif delta < 0:
                        serial_ctrl.send_key('-')

            else:
                logger.debug(f"Unknown message type: {mtype}")

    except WebSocketDisconnect:
        await manager.disconnect(websocket)


# ── API endpoints ─────────────────────────────────────────────────────────

from backend.paths import get_template_path

@app.get("/")
async def root():
    return FileResponse(get_template_path())


@app.get("/dashboard")
async def dashboard():
    return FileResponse(get_template_path())


@app.post("/manual/toggle")
async def toggle_manual_mode():
    """Toggle manual mode on/off."""
    enabled = state.set_manual_mode(not state.get_manual_mode())
    return {"manual_mode": enabled}


# Auto-mode shelf assignment endpoints
@app.get("/assignments")
async def get_assignments():
    """Get all auto-mode shelf assignments."""
    return state.get_all_auto_assignments()


@app.post("/assignments")
async def set_assignment(data: dict):
    """Set auto-mode shelf assignment for a class."""
    class_name = data.get("class")
    shelf = data.get("shelf")
    if not class_name or not shelf:
        return {"error": "Missing class or shelf"}
    success = state.set_auto_assignment(class_name, shelf)
    return {"success": success}


@app.post("/assignments/clear")
async def clear_assignment(data: dict):
    """Clear auto-mode assignment for a class."""
    class_name = data.get("class")
    if not class_name:
        return {"error": "Missing class"}
    state.clear_auto_assignment(class_name)
    return {"success": True}


@app.get("/pending")
async def get_pending():
    """Get pending pick/place operation."""
    return state.get_pending_pick_place()


@app.post("/confirm_pick")
async def confirm_pick(data: dict):
    """Confirm pick operation completed, proceed to place."""
    target_shelf = data.get("shelf")
    if not target_shelf:
        return {"error": "Missing shelf"}
    state.update_pending_step("place")
    # Broadcast place command
    from backend.websocket import manager
    loop = state.main_loop
    if loop and loop.is_running():
        asyncio.run_coroutine_threadsafe(
            manager.broadcast({
                "type": "gantry_goto",
                "shelf": target_shelf,
                "action": "place"
            }),
            loop
        )
    return {"success": True, "step": "place"}


@app.post("/confirm_place")
async def confirm_place(data: dict):
    """Confirm place operation completed."""
    state.clear_pending_pick_place()
    return {"success": True}


@app.get("/status")
async def status():
    """Return current system status."""
    inventory = state.get_inventory()
    gantry_busy = state.get_gantry_busy()
    return {
        "gantry_busy": gantry_busy,
        "inventory": {k: v for k, v in inventory.items()},
        "docking": state.get_docking_detection(),
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)