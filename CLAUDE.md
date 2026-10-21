# CLAUDE.md — Digital Warehouse with Edge AI

## 1. Project Goal

Build a working, vision-guided warehouse system that runs independently on an NVIDIA Jetson Nano and can be accessed securely from a laptop or phone over the internet.

The Jetson is the warehouse computer. The remote browser is only a client.

The system should support:
- Camera-based object detection using the existing trained YOLO model.
- A Three.js digital-twin dashboard and inventory visualization.
- Configurable object-class-to-shelf assignments.
- Docking-point detection triggered by an IR sensor, where supported by the actual hardware integration.
- Task planning and validated warehouse operations.
- Direct Jetson-to-Arduino USB serial communication for physical gantry control.
- Remote dashboard access through Cloudflare Tunnel, with appropriate authentication.
- A deployment configuration compatible with the actual Jetson Nano software environment.

## 2. Existing Project — Preserve It

The current repository contains a FastAPI backend, YOLO inference, inventory logic, WebSocket communication, a Three.js frontend, and supporting files.

Important existing entry points:
- `run.py`: current calibration and server startup workflow.
- `backend/app.py`: FastAPI application and WebSocket handling.
- `backend/config.py`: model and inference configuration.
- `backend/inference.py`: camera and detection pipeline.
- `backend/inventory.py`: inventory and shelf logic.
- `backend/state.py`: shared application state.
- `backend/websocket.py`: WebSocket connection management.
- `templates/index.html`: primary Three.js dashboard.
- `warp.npy`: existing perspective transformation data.
- `shelf_rois.json`: shelf-region configuration.

Verify these paths against the current checkout before editing.

The repository currently has no confirmed Arduino firmware, serial controller, Docker configuration, or agentic planner. Treat those as new integration work unless additional source files are located.

### Preservation rules

- Preserve the existing Three.js scene, dashboard, animations, inventory visualization, and user interactions.
- Do not rewrite the frontend or change frameworks unnecessarily.
- Preserve established API routes, WebSocket message formats, model classes, shelf mappings, and coordinate conventions.
- Remove genuinely redundant code or obsolete files only after verifying they are unused and checking for dependencies.
- Do not reorganize the project for cosmetic reasons.
- Prefer small, focused changes that can be tested quickly.

## 3. Target Architecture

The intended runtime is:

**Remote browser → HTTPS tunnel → Jetson-hosted application → vision and task logic → serial controller → Arduino Mega → gantry**

The camera and Arduino connect directly to the Jetson.

The Jetson runs the backend, compatible YOLO inference, task logic, inventory handling, dashboard server, and serial controller. The Arduino executes its own uploaded firmware.

The laptop must not be required for normal warehouse operation.

Cloudflare Tunnel is the preferred remote-access approach. It provides connectivity, not application hosting. The application and AI processing remain on the Jetson.

Docker should be introduced where practical after checking compatibility with the exact Jetson Nano model and JetPack environment.

## 4. Immediate Priorities

### Priority 1 — Git backup

Establish a fresh Git repository in the correct project root and create a baseline commit before substantial code changes.

Inspect `.gitignore`, the staged file list, model assets, and large files. Keep the repository private when pushing to GitHub.

Do not commit local virtual environments, caches, or generated files unnecessarily. Avoid spending disproportionate time on non-blocking cleanup.

### Priority 2 — Non-interactive inference startup

The Jetson must start without requiring a user to perform interactive perspective calibration.

Inspect `run.py`, `backend/config.py`, `backend/inference.py`, `warp.npy`, and `shelf_rois.json`.

- Reuse verified saved configuration where appropriate.
- Use fixed, configurable camera geometry and docking regions.
- Remove interactive calibration from normal runtime startup.
- Do not invent transformation matrices or ROI coordinates.
- Keep the existing calibration workflow available as a development tool if useful.
- The YOLO model was trained on unwarped images. Feed it raw camera frames or preprocessing consistent with its training data.
- Apply perspective transformation only to parts of the pipeline that demonstrably require it, such as display geometry or coordinate mapping.
- Keep model input geometry separate from digital-twin visualization geometry.

Test startup and detection before and after the change.

### Priority 3 — IR-triggered detection

The intended flow is:

1. Wait for a valid docking-point IR signal.
2. Debounce and confirm the trigger.
3. Capture a short burst of frames after an appropriate settling delay.
4. Run YOLO on training-compatible raw camera frames.
5. Validate detections and update the existing application state.
6. Prevent duplicate processing and duplicate inventory events.
7. Return to waiting when the docking point clears or the operation is safely completed.

First establish how the actual IR sensor communicates with the system. The existing code references sensor messages from an ESP32, but direct Jetson connectivity and working hardware must not be assumed.

Do not fabricate sensor readings or treat frontend sensor UI as proof that the physical integration works.

If the hardware integration is unavailable, implement and test the software state machine using simulated sensor messages, clearly marking hardware validation as pending.

### Priority 4 — Linux portability

- Replace hardcoded Windows file paths with portable paths and configuration.
- Replace Windows-only camera initialization such as `cv2.CAP_DSHOW` with a platform-appropriate implementation.
- Make model, template, camera, and serial-device configuration explicit.
- Avoid dependencies on the current working directory.
- Keep the dependency set compatible with the target environment.

Do not indiscriminately upgrade packages or assume modern Ultralytics/PyTorch versions will run on the original Jetson Nano.

### Priority 5 — Hardware integration

Locate and inspect the actual Arduino firmware before designing the serial protocol.

If the firmware cannot be recovered, document the required protocol and verify the physical controller behavior before implementation.

The Jetson serial controller must validate commands, handle timeouts and disconnections, prevent conflicting commands, and distinguish command transmission from confirmed physical completion.

Do not let an LLM issue arbitrary motor commands. The task planner may select from validated, bounded operations only.

### Priority 6 — Remote deployment

After the application works locally on the Jetson:

- Containerize the compatible runtime where practical.
- Configure camera and serial-device access.
- Add authentication and authorization to the dashboard, API, and WebSockets.
- Configure Cloudflare Tunnel for HTTPS remote access.
- Test access from a different network.
- Keep the serial interface inaccessible directly from the public internet.

The Jetson must remain powered on and connected to the internet for remote access.

## 5. Safety and Reliability

- Preserve existing hardware protections and interlocks.
- Do not invent motor coordinates, limits, firmware behavior, or sensor capabilities.
- Do not run automated tests that unexpectedly move physical hardware.
- Use supervised testing for physical motion changes.
- Treat communication loss and uncertain task completion explicitly.
- A software stop is not a substitute for an appropriate physical emergency stop.
- Do not report physical completion merely because a command was sent.

## 6. Development Rules

Work quickly, but avoid unnecessary rewrites.

For each task:
1. Inspect the relevant code and dependencies.
2. Identify the smallest necessary change.
3. Implement it without breaking unrelated functionality.
4. Run focused tests and report actual results.
5. Summarize changed files, unresolved issues, and the next action.

Do not claim that a feature works without verification. Distinguish mocked tests from actual camera, sensor, Jetson, and hardware tests.

Do not block independent work on optional features or cosmetic refactoring.

## 7. First Execution Plan

1. Establish the fresh Git backup.
2. Make inference startup non-interactive and verify the model input remains consistent with training.
3. Implement the IR-triggered detection state machine, using the real sensor integration if available and simulation otherwise.
4. Fix confirmed Linux portability problems.
5. Validate Jetson compatibility.
6. Integrate the Arduino serial controller and safe task execution.
7. Add Docker deployment and secure remote access.
8. Test the complete end-to-end workflow.

Start with the first incomplete priority. Do not attempt the entire migration in one large change.
