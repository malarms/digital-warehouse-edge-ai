"""
run.py — Smart Warehouse Digital Twin entry point.

Non-interactive startup for Jetson deployment.
Loads camera, starts FastAPI server, runs inference on unwarped frames.
"""

import threading
import time
import uvicorn
import sys
import argparse
from pathlib import Path

# Add backend to path for imports
sys.path.insert(0, str(Path(__file__).resolve().parent))

from backend.config import CAMERA_INDEX as DEFAULT_CAMERA_INDEX
from backend.camera import grab_frame


def start_server() -> tuple[uvicorn.Server, threading.Thread]:
    config = uvicorn.Config(
        "backend.app:app",
        host="0.0.0.0",
        port=8000,
        log_level="info",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True, name="uvicorn")
    thread.start()
    return server, thread


def main():
    parser = argparse.ArgumentParser(
        description="Smart Warehouse Digital Twin — Non-interactive startup",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--camera", type=int, default=DEFAULT_CAMERA_INDEX,
        help=f"Camera index (default: {DEFAULT_CAMERA_INDEX})"
    )
    parser.add_argument(
        "--no-debug", action="store_true",
        help="Skip debug window, run server only (default for headless)"
    )
    args = parser.parse_args()

    print("=" * 60)
    print("  Smart Warehouse Digital Twin — Startup")
    print("=" * 60)

    camera_index = args.camera

    # ── Open camera & grab reference frame ────────────────────────────────
    print(f"\nOpening camera {camera_index}...")
    raw_frame = grab_frame(camera_index)
    if raw_frame is None:
        print(f"ERROR: Cannot open camera {camera_index}. Exiting.")
        sys.exit(1)
    print(f"Camera OK — {raw_frame.shape[1]}x{raw_frame.shape[0]}")

    # ── Start server (no calibration, no ROI drawing) ─────────────────────
    print("\nStarting FastAPI server on http://0.0.0.0:8000 ...")
    server, server_thread = start_server()

    print("Waiting for server to initialise (5 s)...")
    time.sleep(5)

    if not server_thread.is_alive():
        print("ERROR: Server failed to start. Check errors above.")
        sys.exit(1)

    print("Server ready at http://localhost:8000")
    print("  WebSocket : ws://localhost:8000/ws")
    print("  Status    : http://localhost:8000/status")

    # ── Keep alive until Ctrl+C ───────────────────────────────────────────
    print("\nRunning headless. Press Ctrl+C to stop.")
    try:
        while server_thread.is_alive():
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopping server...")
        server.should_exit = True
        server_thread.join(timeout=5)
        print("Done.")


if __name__ == "__main__":
    main()