#!/usr/bin/env python3
"""
Gantry serial <-> WebSocket bridge  (BRIDGE v7 - queue + reliable stop + IR shelf status, docking sent as "A")
IR sensors (read on the Arduino): pin10 = docking (sent as A), pin11 = B, pin12 = C, pin13 = D
Defaults: COM4 @ 115200
"""
import argparse, asyncio, re, json, time, threading
import serial
import websockets

try:
    import msvcrt            # Windows only (terminal hotkey)
except ImportError:
    msvcrt = None

KEY_MAP_DOWN = {'w': 'w', 's': 's', 'a': 'a', 'd': 'd', 'arrowup': 'u', 'arrowdown': 'n'}
KEY_MAP_UP   = {'w': 'W', 's': 'S', 'a': 'A', 'd': 'D', 'arrowup': 'U', 'arrowdown': 'N'}

# Motion commands: shelf name -> Arduino digit (unchanged)
SHELF_KEY_MAP = {
    "docking": "1",
    "a": "2", "b": "3", "c": "4", "d": "5", "e": "6", "f": "7",
}

# Names used ONLY in outgoing IR messages (Arduino still prints "docking")
IR_NAME_MAP = {"docking": "A"}
SEND_SENSOR_MSGS = False     # True = also send {"type":"sensor","shelf":..,"weight_kg":0,"ir_blocked":..}

SPEED_KEYS = {'+': '+', '=': '+', '-': '-', '_': '-'}

HOME_KEYS = {'z': 'z', 'h': 'h', 'j': 'j'}
HOME_COOLDOWN_S = 2.0
last_home_time = {k: 0.0 for k in HOME_KEYS}

# ---------- STOP ----------
STOP_KEYS = {'escape', 'esc', ' ', 'space', 'spacebar', 'x', 'q', '27'}
STOP_TYPES = {'gantry_stop', 'stop', 'abort', 'gantry_abort', 'estop'}
BLOCK_SECONDS = 5.0          # ignore resent copies of the stopped shelf commands

EVENT_RE = re.compile(
    r'^(>> Starting sequence|>> Sequence|>> Waypoint|Sequence aborted|'
    r'Sequence already running|Goto complete|Goto in progress|'
    r'X zeroed|Y zeroed|All 3 axes zeroed)'
)

POS_RE = re.compile(
    r'POS\s+X:\s*(-?[\d.]+)\s+Y:\s*(-?[\d.]+)\s+Z:\s*(-?[\d.]+)'
    r'(?:.*?DELAY\s+X:\s*(\d+)\s+Y:\s*(\d+)\s+Z:\s*(\d+))?'
)

# ---------- IR SHELF OCCUPANCY ----------
# Arduino prints e.g. "SHELF docking:1 b:0 c:1 d:0"  (1 = filled)
SHELF_RE = re.compile(r'^SHELF\s+(.+)$')
shelf_state = {}             # last known occupancy by Arduino name, e.g. {"docking": True, "b": False, ...}


def parse_position(line):
    m = POS_RE.match(line)
    if not m:
        return None
    out = {"x": float(m.group(1)), "y": float(m.group(2)), "z": float(m.group(3))}
    if m.group(4):
        out["delay_x"] = int(m.group(4))
        out["delay_y"] = int(m.group(5))
        out["delay_z"] = int(m.group(6))
    return out


def parse_shelf(line):
    """'SHELF docking:1 b:0 c:1 d:0' -> {'docking': True, 'b': False, 'c': True, 'd': False}"""
    m = SHELF_RE.match(line)
    if not m:
        return None
    out = {}
    for pair in m.group(1).split():
        name, _, val = pair.partition(':')
        if val in ('0', '1'):
            out[name] = (val == '1')
    return out or None


def ir_name(name):
    return IR_NAME_MAP.get(name, name.upper())


def shelf_message(shelves):
    """WebSocket message. 'docking' is sent as 'A'; ids still use the Arduino numbering (1,3,4,5)."""
    by_id = {SHELF_KEY_MAP[name]: filled
             for name, filled in shelves.items() if name in SHELF_KEY_MAP}
    renamed = {ir_name(name): filled for name, filled in shelves.items()}
    return json.dumps({"type": "shelf_status",
                       "shelves": renamed,            # {"A": true, "B": false, "C": true, "D": false}
                       "shelves_by_id": by_id})       # {"1": true, "3": false, "4": true, "5": false}


async def send_sensor_msgs(ws, shelves):
    if not SEND_SENSOR_MSGS:
        return
    for name, filled in shelves.items():
        await ws.send(json.dumps({
            "type": "sensor",
            "shelf": ir_name(name),
            "weight_kg": 0,
            "ir_blocked": filled
        }))


state = {"active": False, "current": None, "queue": [],
         "blocked": set(), "block_until": 0.0}


def send_char(ser, ch):
    ser.write(ch.encode())
    print(f"Sent to Arduino: {ch!r}")


def emergency_stop(ser, source="frontend"):
    # remember which shelves were running/queued so resent clicks don't restart them
    blocked = set(state["queue"])
    if state["current"]:
        blocked.add(state["current"])
    state["blocked"] = blocked
    state["block_until"] = time.monotonic() + BLOCK_SECONDS

    state["active"] = False
    state["current"] = None
    state["queue"].clear()

    try:
        ser.write(b' ')
        ser.flush()
    except Exception as e:
        print(f"STOP write failed: {e}")
    print(f">> STOP ({source}) - motors halted, queue cleared")


def request_shelf(ser, ch, name):
    """Run now if idle, otherwise queue. Ignores repeats and just-stopped shelves."""
    if time.monotonic() < state["block_until"]:
        if ch in state["blocked"]:
            return                       # resent copy of a stopped command
        state["blocked"] = set()         # a different shelf was clicked: unblock
        state["block_until"] = 0.0

    if not state["active"]:
        state["active"] = True
        state["current"] = ch
        send_char(ser, ch)
        return
    if ch == state["current"] or ch in state["queue"]:
        return
    state["queue"].append(ch)
    print(f"Busy - queued shelf {name} ({ch!r}), queue={state['queue']}")


async def on_sequence_finished(ser):
    state["active"] = False
    state["current"] = None
    if state["queue"]:
        await asyncio.sleep(0.3)
        if not state["queue"]:           # stop may have cleared it during the wait
            return
        ch = state["queue"].pop(0)
        state["active"] = True
        state["current"] = ch
        send_char(ser, ch)
        print(f"Sent queued shelf command {ch!r}")


def terminal_stop_listener(ser):
    while True:
        ch = msvcrt.getwch()
        if ch in (' ', 'x', 'q', '\x1b'):
            emergency_stop(ser, "terminal")


async def serial_reader(ser, ws):
    loop = asyncio.get_running_loop()
    while True:
        raw = await loop.run_in_executor(None, ser.readline)
        line = raw.decode('utf-8', errors='ignore').strip()
        if not line:
            continue

        pos = parse_position(line)
        if pos:
            await ws.send(json.dumps({"type": "gantry_status", **pos}))
            continue

        shelves = parse_shelf(line)
        if shelves is not None:
            if shelves != shelf_state:
                print(f"Shelves: {shelves}")          # log only on change
            shelf_state.clear()
            shelf_state.update(shelves)
            await ws.send(shelf_message(shelves))
            await send_sensor_msgs(ws, shelves)
            continue

        print(f"Arduino: {line}")

        if line.startswith(">> Starting sequence"):
            state["active"] = True
        elif line.startswith(">> Sequence") and "COMPLETE" in line:
            await on_sequence_finished(ser)
        elif line.startswith("Sequence aborted"):
            state["active"] = False
            state["current"] = None
            state["queue"].clear()

        if EVENT_RE.search(line):
            await ws.send(json.dumps({"type": "gantry_event", "text": line}))


async def ws_listener(ser, ws):
    async for raw in ws:
        try:
            msg = json.loads(raw)
        except Exception:
            continue

        mtype = str(msg.get("type", "")).lower()

        # --- stop sent as its own message type ---
        if mtype in STOP_TYPES:
            emergency_stop(ser, f"msg:{mtype}")
            continue

        # --- shelf click ---
        if mtype == "gantry_goto":
            shelf = msg.get("shelf")
            if shelf is not None:
                ch = SHELF_KEY_MAP.get(str(shelf).lower())
                if ch:
                    request_shelf(ser, ch, shelf)
                else:
                    print(f"Unknown shelf: {shelf!r}")
                continue
            if "x" in msg and "y" in msg:
                try:
                    x, y = float(msg["x"]), float(msg["y"])
                except (TypeError, ValueError):
                    print("Bad goto coordinates")
                    continue
                ser.write(f"G{x:.2f},{y:.2f}\n".encode())
                print(f"Sent to Arduino: G{x:.2f},{y:.2f}")
            continue

        if mtype != "gantry_key":
            if mtype not in ("gantry_status", "gantry_event", "shelf_status", "sensor"):
                print(f"WS msg (ignored): {msg}")      # shows what the frontend really sends
            continue

        # --- key events ---
        key = str(msg.get("key", msg.get("code", ""))).lower()
        pressed = bool(msg.get("pressed", True))

        # stop works on ANY event for a stop key, regardless of 'pressed'
        if key in STOP_KEYS:
            emergency_stop(ser, f"key:{key}")
            continue

        ch = None
        if key in KEY_MAP_DOWN:
            ch = KEY_MAP_DOWN[key] if pressed else KEY_MAP_UP[key]
        elif key in HOME_KEYS and pressed:
            now = time.monotonic()
            if now - last_home_time[key] >= HOME_COOLDOWN_S:
                last_home_time[key] = now
                ch = HOME_KEYS[key]
        elif key in SPEED_KEYS and pressed:
            ch = SPEED_KEYS[key]
        else:
            print(f"Key ignored: {key!r} pressed={pressed}")

        if ch:
            send_char(ser, ch)


async def run_once(ser, ws_url):
    async with websockets.connect(ws_url) as ws:
        print("Bridge connected")
        # push the last known shelf occupancy so a fresh frontend isn't blank
        if shelf_state:
            await ws.send(shelf_message(dict(shelf_state)))
            await send_sensor_msgs(ws, dict(shelf_state))
        tasks = [asyncio.create_task(serial_reader(ser, ws)),
                 asyncio.create_task(ws_listener(ser, ws))]
        try:
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
            for t in pending:
                t.cancel()
            for t in done:
                t.result()
        finally:
            for t in tasks:
                t.cancel()


async def main():
    p = argparse.ArgumentParser()
    p.add_argument('--port', default='COM4')
    p.add_argument('--baud', type=int, default=115200)
    p.add_argument('--ws', default='ws://10.177.169.202:8000/ws')
    args = p.parse_args()

    ser = serial.Serial(args.port, args.baud, timeout=1)
    time.sleep(2.0)
    ser.reset_input_buffer()
    print(f"BRIDGE v7 (queue + stop + IR, docking->A) - Serial opened on {args.port} @ {args.baud}")

    if msvcrt:
        threading.Thread(target=terminal_stop_listener, args=(ser,), daemon=True).start()
        print("Terminal hotkey: click this window and press Space / X / Q / Esc to stop")

    try:
        while True:
            try:
                await run_once(ser, args.ws)
            except Exception as e:
                emergency_stop(ser, "connection lost")
                print(f"Connection lost ({e}), retrying...")
                await asyncio.sleep(2)
    finally:
        try:
            ser.write(b' ')
            ser.close()
        except Exception:
            pass


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Bye")