"""
serial_ctrl.py — Integrated Arduino serial controller for Jetson backend.

Replaces the standalone bridge process. Runs inside the FastAPI application
lifecycle and communicates via the existing backend state and WebSocket manager.

Protocol assumptions (from gantry_controller.ino v8):
- Shelf movement commands: single char '1'..'7' (docking=1, A=2, B=3, C=4, D=5, E=6, F=7)
- G-code XY moves: 'G<x>,<y>\n'
- Manual jog keys: w/s/a/d (lowercase press, uppercase release), u/n for Z
- Home keys: h/j/z
- Speed keys: +/-
- Stop: space character ' '
- Arduino responses:
  - Position: 'POS X:<x> Y:<y> Z:<z> | RAW_STEPS X:<x> Y:<y> Z:<z> | DELAY X:<dx> Y:<dy> Z:<dz>'
  - Shelf occupancy: 'SHELF docking:1 b:0 c:1 d:0' (1=filled)
  - Events: '>> Starting sequence', '>> Sequence COMPLETE', 'Sequence aborted', etc.
"""

import asyncio
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

import serial

import backend.state as state
from backend.websocket import manager
from backend.config import SHELF_TO_SLOT

logger = logging.getLogger("warehouse.serial")


# ── Mappings ────────────────────────────────────────────────────────────────

# Shelf name -> Arduino command char (MUST match firmware gantry_controller.ino)
# Firmware v8 sequences (lines 353-359):
#   '1' = SEQ_DOCKING
#   '2' = SEQ_A
#   '3' = SEQ_B
#   '4' = SEQ_C
#   '5' = SEQ_D
#   '6' = SEQ_E
#   '7' = SEQ_F
# NOTE: Firmware ONLY has 6 shelves (A-F), NO G shelf!
SHELF_TO_CMD = {
    "docking": "1",
    "A": "2", "B": "3", "C": "4", "D": "5", "E": "6", "F": "7",
}

# Reverse mapping for parsing Arduino 'SHELF' messages
CMD_TO_SHELF = {v: k for k, v in SHELF_TO_CMD.items()}

# Frontend shelf names (from SHELF_COORDS_MM in index.html)
# Frontend has: docking, A, B, C, D, E, F (no G)
FRONTEND_SHELVES = {"docking", "A", "B", "C", "D", "E", "F"}

# Arduino IR sensor shelf names (from firmware IR_NAMES: {"docking", "b", "c", "d"})
# Frontend expects 'A' for docking, 'B'/'C'/'D' for others
IR_TO_FRONTEND = {
    "docking": "A",
    "b": "B", "c": "C", "d": "D",
}

# Valid shelves that can be commanded (excludes G which doesn't exist in firmware)
VALID_SHELVES = set(SHELF_TO_CMD.keys())

# Key mappings for manual control (MUST match firmware gantry_controller.ino)
# Firmware v8 (lines 360-381):
#   'w' = X+ (DIR1 HIGH), 'W' = X stop
#   's' = X- (DIR1 LOW),  'S' = X stop
#   'a' = Y+ (Y_POS),     'A' = Y stop
#   'd' = Y- (Y_NEG),     'D' = Y stop
#   'u' = Z+ (Z_POS),     'U' = Z stop
#   'n' = Z- (Z_NEG),     'N' = Z stop
#   'h' = homeX, 'j' = homeY, 'z' = home all
#   '+' = speed up, '-' = speed down
#   ' ' (space) = emergency stop
KEY_MAP_DOWN = {
    'w': 'w', 's': 's', 'a': 'a', 'd': 'd',
    'u': 'u', 'n': 'n',
}
KEY_MAP_UP = {
    'w': 'W', 's': 'S', 'a': 'A', 'd': 'D',
    'u': 'U', 'n': 'N',
}

# Home keys from firmware: h=homeX, j=homeY, z=homeAll
HOME_KEYS = {'h': 'h', 'j': 'j', 'z': 'z'}
SPEED_KEYS = {'+': '+', '-': '-'}

STOP_KEYS = {'escape', 'esc', ' ', 'space', 'spacebar', 'x', 'q'}
STOP_TYPES = {'gantry_stop', 'stop', 'abort', 'gantry_abort', 'estop'}

# Regexes for Arduino responses (MUST match firmware gantry_controller.ino v8)
# Position: "POS X:<x> Y:<y> Z:<z> | RAW_STEPS X:<x> Y:<y> Z:<z> | DELAY X:<dx> Y:<dy> Z:<dz>"
POS_RE = re.compile(
    r'POS\s+X:\s*(-?[\d.]+)\s+Y:\s*(-?[\d.]+)\s+Z:\s*(-?[\d.]+)'
    r'(?:\s*\|\s*RAW_STEPS\s+X:\s*(-?\d+)\s+Y:\s*(-?\d+)\s+Z:\s*(-?\d+))?'
    r'(?:\s*\|\s*DELAY\s+X:\s*(\d+)\s+Y:\s*(\d+)\s+Z:\s*(\d+))?'
)

# Shelf occupancy: "SHELF docking:1 b:0 c:1 d:0"
SHELF_RE = re.compile(r'^SHELF\s+(.+)$')

# Event detection (firmware lines):
# ">> Starting sequence: ..."
# ">> Waypoint X/Y: ..."
# ">> Sequence Shelf A COMPLETE"
# "Sequence aborted."
# "Goto complete."
# "X zeroed."
# "Y zeroed."
# "All 3 axes zeroed."
EVENT_RE = re.compile(
    r'^(>> Starting sequence|>> Sequence|>> Waypoint|Sequence aborted|'
    r'Sequence already running|Goto complete|Goto in progress|'
    r'X zeroed|Y zeroed|All 3 axes zeroed)'
)


# ── Serial Controller State ────────────────────────────────────────────────

class SerialState(Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    ERROR = "error"


@dataclass
class GantryQueue:
    """Thread-safe gantry command queue with stop blocking."""
    active: bool = False
    current: Optional[str] = None
    queue: list = field(default_factory=list)
    blocked: set = field(default_factory=set)
    block_until: float = 0.0
    lock: threading.Lock = field(default_factory=threading.Lock)

    BLOCK_SECONDS = 5.0

    def is_blocked(self, cmd: str) -> bool:
        with self.lock:
            if time.monotonic() < self.block_until:
                return cmd in self.blocked
            # Block expired
            self.blocked.clear()
            self.block_until = 0.0
            return False

    def block_commands(self, cmds: set):
        with self.lock:
            self.blocked = set(cmds)
            self.block_until = time.monotonic() + self.BLOCK_SECONDS

    def clear_block(self):
        with self.lock:
            self.blocked.clear()
            self.block_until = 0.0

    def request(self, cmd: str) -> bool:
        """Returns True if command sent immediately, False if queued."""
        with self.lock:
            if self.is_blocked(cmd):
                return False
            if not self.active:
                self.active = True
                self.current = cmd
                return True
            if cmd == self.current or cmd in self.queue:
                return False
            self.queue.append(cmd)
            return False

    def on_sequence_complete(self) -> Optional[str]:
        """Returns next command to send, or None."""
        with self.lock:
            self.active = False
            self.current = None
            if self.queue:
                next_cmd = self.queue.pop(0)
                self.active = True
                self.current = next_cmd
                return next_cmd
            return None

    def emergency_stop(self) -> set:
        """Returns set of blocked commands."""
        with self.lock:
            blocked = set(self.queue)
            if self.current:
                blocked.add(self.current)
            self.blocked = blocked
            self.block_until = time.monotonic() + self.BLOCK_SECONDS
            self.active = False
            self.current = None
            self.queue.clear()
            return blocked


# ── Serial Controller ──────────────────────────────────────────────────────

class SerialController:
    """
    Manages serial connection to Arduino Mega.
    Integrates with FastAPI lifecycle and WebSocket manager.
    """

    def __init__(
        self,
        port: str = "/dev/ttyACM0",
        baud: int = 115200,
        dry_run: bool = False,
        reconnect_interval: float = 5.0,
    ):
        self.port = port
        self.baud = baud
        self.dry_run = dry_run
        self.reconnect_interval = reconnect_interval

        self._ser: Optional[serial.Serial] = None
        self._state = SerialState.DISCONNECTED
        self._reader_task: Optional[asyncio.Task] = None
        self._shutdown = False
        self._gantry = GantryQueue()
        self._last_shelf_status: dict = {}

    # ── Lifecycle ──────────────────────────────────────────────────────────

    async def start(self):
        """Start the serial controller (called at app startup)."""
        logger.info(f"Starting SerialController (port={self.port}, baud={self.baud}, dry_run={self.dry_run})")
        if self.dry_run:
            self._state = SerialState.CONNECTED
            logger.info("SerialController running in DRY-RUN mode (no physical serial)")
            return

        self._shutdown = False
        await self._connect_with_retry()

    async def stop(self):
        """Stop the serial controller (called at app shutdown)."""
        logger.info("Stopping SerialController...")
        self._shutdown = True
        if self._reader_task:
            self._reader_task.cancel()
            try:
                await self._reader_task
            except asyncio.CancelledError:
                pass
        await self._close_port()

    async def _connect_with_retry(self):
        while not self._shutdown:
            try:
                await self._open_port()
                self._state = SerialState.CONNECTED
                self._reader_task = asyncio.create_task(self._reader_loop())
                logger.info("Serial connection established")
                # Send initial shelf status if we have cached data
                if self._last_shelf_status:
                    await self._broadcast_shelf_status(self._last_shelf_status)
                return
            except Exception as e:
                self._state = SerialState.ERROR
                logger.warning(f"Serial connection failed: {e}. Retrying in {self.reconnect_interval}s...")
                await asyncio.sleep(self.reconnect_interval)

    async def _open_port(self):
        self._ser = serial.Serial(
            port=self.port,
            baudrate=self.baud,
            timeout=1,
            write_timeout=1,
        )
        # Allow Arduino to reset
        await asyncio.sleep(2.0)
        self._ser.reset_input_buffer()
        # Ensure clean state
        if not self.dry_run:
            self._ser.write(b' ')
            self._ser.flush()

    async def _close_port(self):
        if self._ser and self._ser.is_open:
            try:
                self._ser.write(b' ')
                self._ser.flush()
            except Exception:
                pass
            self._ser.close()
        self._ser = None
        self._state = SerialState.DISCONNECTED

    # ── Command Sending ────────────────────────────────────────────────────

    def _write_raw(self, data: bytes) -> bool:
        """Write raw bytes to serial port. Returns success."""
        if self.dry_run:
            logger.debug(f"DRY-RUN write: {data!r}")
            return True
        if not self._ser or not self._ser.is_open:
            logger.warning("Serial port not open, cannot write")
            return False
        try:
            self._ser.write(data)
            self._ser.flush()
            return True
        except Exception as e:
            logger.error(f"Serial write failed: {e}")
            return False

    def send_shelf_cmd(self, shelf: str) -> bool:
        """Queue a shelf movement command. Returns True if sent immediately."""
        cmd = SHELF_TO_CMD.get(shelf.upper() if shelf != "docking" else "docking")
        if not cmd:
            logger.warning(f"Unknown shelf: {shelf}")
            return False

        if self._gantry.request(cmd):
            # Send immediately
            return self._write_raw(cmd.encode())
        else:
            logger.info(f"Gantry busy - queued {shelf} ({cmd!r})")
            return True  # Queued successfully

    def send_gcode(self, x: float, y: float) -> bool:
        """Send G-code XY move."""
        gcode = f"G{x:.2f},{y:.2f}\n"
        return self._write_raw(gcode.encode())

    def send_key(self, key_char: str) -> bool:
        """Send manual jog / home / speed key."""
        return self._write_raw(key_char.encode())

    def emergency_stop(self, source: str = "api") -> bool:
        """Emergency stop: send space, clear queue, block retries."""
        blocked = self._gantry.emergency_stop()
        logger.info(f"EMERGENCY STOP ({source}) - blocked: {blocked}")
        return self._write_raw(b' ')

    # ── Reader Loop ────────────────────────────────────────────────────────

    async def _reader_loop(self):
        """Background task: read lines from Arduino and process."""
        loop = asyncio.get_running_loop()
        logger.info("Serial reader loop started")

        while not self._shutdown:
            try:
                raw = await loop.run_in_executor(None, self._ser.readline)
                if not raw:
                    continue
                line = raw.decode('utf-8', errors='ignore').strip()
                if not line:
                    continue

                await self._process_line(line)

            except serial.SerialException as e:
                logger.error(f"Serial error: {e}. Attempting reconnect...")
                await self._handle_disconnect()
                break
            except Exception as e:
                logger.error(f"Reader loop error: {e}")
                await asyncio.sleep(0.1)

    async def _handle_disconnect(self):
        self._state = SerialState.DISCONNECTED
        if self._reader_task:
            self._reader_task.cancel()
        await self._close_port()
        if not self._shutdown:
            await self._connect_with_retry()

    async def _process_line(self, line: str):
        """Parse and handle one line from Arduino."""

        # Position updates
        pos = self._parse_position(line)
        if pos:
            await self._broadcast_position(pos)
            return

        # Shelf occupancy (IR sensors)
        shelves = self._parse_shelf(line)
        if shelves is not None:
            await self._handle_shelf_status(shelves)
            return

        # Log all other Arduino output
        logger.debug(f"Arduino: {line}")

        # Event detection
        if EVENT_RE.search(line):
            await manager.broadcast({"type": "gantry_event", "text": line})

        # Sequence state tracking
        if line.startswith(">> Starting sequence"):
            self._gantry.active = True
        elif "COMPLETE" in line and line.startswith(">> Sequence"):
            await self._on_sequence_complete()
        elif line.startswith("Sequence aborted"):
            self._gantry.active = False
            self._gantry.current = None
            with self._gantry.lock:
                self._gantry.queue.clear()

    def _parse_position(self, line: str) -> Optional[dict]:
        """Parse firmware POS line:
        'POS X:123.4 Y:56.7 Z:8.9 | RAW_STEPS X:1234 Y:567 Z:89 | DELAY X:200 Y:100 Z:200'
        """
        m = POS_RE.match(line)
        if not m:
            return None
        out = {
            "x": float(m.group(1)),
            "y": float(m.group(2)),
            "z": float(m.group(3)),
        }
        # RAW_STEPS (groups 4,5,6) - optional
        if m.group(4):
            out["raw_x"] = int(m.group(4))
            out["raw_y"] = int(m.group(5))
            out["raw_z"] = int(m.group(6))
        # DELAY (groups 7,8,9) - optional
        if m.group(7):
            out["delay_x"] = int(m.group(7))
            out["delay_y"] = int(m.group(8))
            out["delay_z"] = int(m.group(9))
        return out

    def _parse_shelf(self, line: str) -> Optional[dict]:
        """Parse 'SHELF docking:1 b:0 c:1 d:0' -> {shelf: bool}"""
        m = SHELF_RE.match(line)
        if not m:
            return None
        out = {}
        for pair in m.group(1).split():
            name, _, val = pair.partition(':')
            if val in ('0', '1'):
                out[name] = (val == '1')
        return out or None

    async def _on_sequence_complete(self):
        """Called when Arduino reports sequence complete."""
        next_cmd = self._gantry.on_sequence_complete()
        if next_cmd:
            # Small delay before sending next queued command
            await asyncio.sleep(0.3)
            if self._gantry.current == next_cmd:  # Still valid (not stopped)
                self._write_raw(next_cmd.encode())
                logger.info(f"Sent queued command {next_cmd!r}")

    # ── WebSocket Broadcasting ────────────────────────────────────────────

    async def _broadcast_position(self, pos: dict):
        """Broadcast gantry position to all WebSocket clients."""
        await manager.broadcast({"type": "gantry_status", **pos})

    async def _handle_shelf_status(self, shelves: dict):
        """Process IR shelf occupancy from Arduino."""
        # Convert Arduino names (docking, b, c, d) to frontend names (A, B, C, D)
        frontend_shelves = {}
        for name, filled in shelves.items():
            fname = IR_TO_FRONTEND.get(name, name.upper())
            frontend_shelves[fname] = filled

        # Also build by_id mapping (1, 2, 3, 4, 5...)
        by_id = {}
        for name, filled in shelves.items():
            cmd = SHELF_TO_CMD.get(name)
            if cmd:
                by_id[cmd] = filled

        # Only broadcast if changed
        if frontend_shelves != self._last_shelf_status:
            self._last_shelf_status = frontend_shelves
            msg = json.dumps({
                "type": "shelf_status",
                "shelves": frontend_shelves,
                "shelves_by_id": by_id,
            })
            await manager.broadcast(msg)
            logger.info(f"Shelf status update: {frontend_shelves}")

    # ── Public API ────────────────────────────────────────────────────────

    def get_state(self) -> SerialState:
        return self._state

    def is_connected(self) -> bool:
        return self._state == SerialState.CONNECTED


# ── Global Instance ────────────────────────────────────────────────────────

_serial_controller: Optional[SerialController] = None


def get_serial_controller() -> Optional[SerialController]:
    return _serial_controller


async def init_serial_controller(
    port: str = "/dev/ttyACM0",
    baud: int = 115200,
    dry_run: bool = False,
) -> SerialController:
    """Initialize the global serial controller."""
    global _serial_controller
    _serial_controller = SerialController(port=port, baud=baud, dry_run=dry_run)
    await _serial_controller.start()
    return _serial_controller


async def shutdown_serial_controller():
    """Shutdown the global serial controller."""
    global _serial_controller
    if _serial_controller:
        await _serial_controller.stop()
        _serial_controller = None