# CLAUDE.md — Digital Warehouse with Edge AI

## 1. Project Overview

This project is a vision-guided autonomous warehouse system that combines computer vision, a physical gantry, inventory management, a web dashboard, and eventually agentic task planning.

The long-term objective is to create a self-contained warehouse system that runs on an NVIDIA Jetson Nano and can be accessed securely from a laptop or phone over the internet, including when the remote device is on a completely different network.

The Jetson is the warehouse computer. It must operate the warehouse independently of the developer's laptop.

### Core architectural requirements

- The Jetson Nano runs the warehouse application and performs supported AI inference locally.
- The camera connects directly to the Jetson.
- The Arduino Mega connects directly to the Jetson over USB serial.
- The Arduino executes its uploaded firmware and controls the gantry through the appropriate motor-control hardware.
- The Jetson backend communicates with the Arduino and manages warehouse tasks.
- The dashboard is served by the Jetson and can be accessed remotely.
- Cloudflare Tunnel is the preferred proposed remote-access solution, subject to compatibility and security validation.
- The application, AI inference, inventory logic, and hardware control must not depend on a cloud-hosted application server.
- The remote browser is a client, not the warehouse server.
- Docker should be used where practical and compatible with the Jetson's hardware and operating system.

Cloudflare Tunnel is an external connectivity dependency. It relays remote traffic but does not run the warehouse's AI application.

## 2. Your Role

Act as a careful senior engineer responsible for understanding, stabilizing, extending, and deploying an existing hardware-integrated software project.

Prioritize correctness, maintainability, physical safety, compatibility, and preservation of working functionality over unnecessary rewrites or architectural complexity.

Do not assume the repository is identical to project reports, previous descriptions, another development machine, or an earlier version of the application. The checked-out source code and actual hardware behavior are the primary evidence of implementation.

## 3. Mandatory First Step: Repository Audit

Before implementing features, inspect the existing repository and report what is actually present.

Do not modify files during the initial audit.

Investigate:

1. The repository's directory structure and existing entry points.
2. Backend framework, API routes, configuration, dependencies, and startup behavior.
3. Existing frontend HTML, JavaScript, CSS, assets, and build configuration.
4. Whether Three.js is genuinely present. Search for imports, dependencies, `THREE`, `WebGLRenderer`, `Scene`, `PerspectiveCamera`, `OrbitControls`, relevant canvas rendering, and associated assets.
5. Existing dashboard behavior, animations, digital-twin functionality, and API/WebSocket dependencies.
6. YOLO model files, loading logic, inference pipeline, class labels, and model paths.
7. Existing WebSocket message types and their producers and consumers.
8. Any Arduino sketches, serial communication modules, bridge applications, motor-control protocols, or sensor integrations.
9. Existing inventory logic, shelf assignments, logging, notifications, and persistence.
10. Python and system dependencies, hardware requirements, Docker configuration, and Jetson compatibility.
11. Hardcoded paths, embedded credentials, configuration problems, and deployment assumptions.
12. Existing tests, scripts, documentation, and available test fixtures.

### Audit rules

- Distinguish confirmed implementation, partial implementation, planned functionality, and unknowns.
- Cite specific filenames and relevant functions when explaining findings.
- If the Arduino firmware or serial bridge is absent, state that explicitly.
- If the expected Three.js implementation cannot be found, do not claim it exists in the current checkout. Recommend locating the correct source or backup before modifying the frontend.
- Do not invent a serial protocol, motor coordinate system, API contract, or hardware capability.
- Do not claim that the application works until the relevant behavior has been verified.
- After the audit, provide a concise architecture summary, identified risks, missing components, and a prioritized implementation plan.
- Wait for approval before making broad architectural changes.

## 4. Preserve the Existing Application

This is an existing project, not a blank-slate application.

- Preserve working frontend functionality and established backend behavior.
- Do not replace the frontend framework or rewrite the dashboard merely because another approach appears simpler.
- Do not reorganize directories without a demonstrated need and approval.
- Do not remove existing features to simplify integration.
- Preserve existing API routes, WebSocket behavior, message formats, object-class names, coordinate conventions, and task semantics unless a deliberate, documented change is necessary.
- Trace dependencies before changing a function or message format.
- Make small, focused changes rather than unrelated batches of modifications.
- Explain breaking changes and obtain approval before introducing them.
- Keep a record of the baseline behavior and verify that existing functionality still works after each significant change.

When the actual code conflicts with older documentation, identify the discrepancy and update documentation only after establishing the correct behavior.

## 5. Target Runtime Architecture

The intended runtime is:

**Remote browser → secure remote-access layer → Jetson-hosted dashboard and backend → vision/task logic → serial controller → Arduino Mega → gantry**

The camera connects to the Jetson. The Arduino connects to the Jetson over USB serial.

### Jetson responsibilities

The Jetson is intended to run:

- The backend and API.
- The dashboard server and existing frontend assets.
- YOLO inference, provided the chosen model and runtime are compatible with the target device.
- Inventory and shelf-assignment logic.
- The task planner and execution-state management.
- The serial controller that communicates with the Arduino.
- Required logging, configuration, and persistence services.

The exact division into processes or Docker containers should be chosen after inspecting the current application and validating Jetson resource constraints.

### Arduino responsibilities

The Arduino Mega runs its own uploaded firmware.

Its responsibilities may include:

- Receiving supported commands from the Jetson.
- Validating command syntax and parameters.
- Executing bounded, predefined motion routines.
- Interacting with motor drivers and available sensors.
- Reporting status, faults, and completion where supported by the firmware.

The Arduino firmware is not a Docker container. Its source code should be maintained in the project repository when available, preferably under an appropriate firmware directory that fits the existing structure.

Firmware compilation and uploading are separate from running the Jetson's Docker containers.

Do not invent or replace the existing firmware protocol without inspecting the actual Arduino sketch, hardware configuration, and working physical setup.

## 6. Jetson Nano Compatibility

Never assume software that works on a MacBook or a standard x86-64 computer will run on the Jetson Nano.

Before deployment, verify:

- The exact Jetson Nano model and available memory.
- JetPack, L4T, Ubuntu, Python, CUDA, and relevant system-library versions.
- Compatibility of PyTorch, Ultralytics, YOLO, OpenCV, and other required packages.
- Whether the selected model can load and perform inference on the target.
- Available storage, RAM, CPU/GPU utilization, and realistic inference latency.
- USB camera and Arduino serial-device access.
- Docker image architecture and availability of compatible dependencies.

The original Jetson Nano has significant resource and software-version constraints. Do not assume modern framework versions or container images will work on it.

Keep the existing trained model when feasible. Do not silently substitute another model, retrain it, change its class labels, or claim equivalent performance without testing.

If a required dependency is incompatible, explain the issue and propose alternatives before making major changes.

## 7. Docker and Runtime Configuration

Use Docker where it improves reproducibility without compromising hardware access or performance.

- Build images for the actual Jetson architecture and supported software stack.
- Keep environment-specific configuration outside application source code.
- Use `.env.example` for documented configuration names and safe example values.
- Never commit real credentials, API keys, passwords, tokens, or private connection details.
- Add appropriate entries to `.gitignore` for environment files, secrets, caches, logs, generated artifacts, and other sensitive files.
- Mount the model and required persistent data explicitly when appropriate.
- Configure camera and serial-device access deliberately, including device permissions.
- Avoid privileged containers unless a specific requirement is demonstrated and no safer option is practical.
- Keep firmware uploading separate from ordinary application startup.
- Avoid unnecessary services that consume the Jetson's limited resources.

Do not assume Docker Compose is already configured. Inspect the project first and introduce container configuration incrementally.

## 8. Serial Communication and Hardware Integration

The Jetson backend must be the sole owner of the Arduino's serial connection during normal operation.

Before implementing serial communication, establish the real firmware protocol from available source code or verified hardware documentation.

The serial controller should, where supported by the actual protocol:

- Initialize the correct serial device and baud rate.
- Use explicit command framing and parameter validation.
- Avoid sending duplicate commands accidentally.
- Handle timeouts, malformed responses, device disconnection, and reconnection.
- Distinguish command acceptance from physical execution and confirmed completion.
- Maintain execution state and correlate responses with tasks where possible.
- Prevent conflicting simultaneous operations.
- Report hardware faults and uncertain execution states to the backend.
- Recover safely from backend restarts and communication failures.

Do not assume that a successful serial write means the gantry physically completed its movement.

Do not automatically repeat a movement command after a timeout unless the operation's state and retry safety have been established.

Never conduct automated tests that unexpectedly move physical hardware.

## 9. Agentic Task Planning

The intended system includes an agentic task planner to help interpret warehouse requests and coordinate supported operations.

The agent may help with:

- Translating user requests into structured warehouse tasks.
- Selecting among approved operations.
- Resolving object classes and configured shelf destinations.
- Tracking task state and execution results.
- Reporting errors and requesting clarification when necessary.

The agent must not have unrestricted authority over motors or hardware.

Use a constrained architecture:

1. Interpret the request.
2. Produce a structured task proposal.
3. Validate the proposal against schemas, permissions, inventory rules, and available operations.
4. Execute only supported and approved actions.
5. Track acknowledgements, physical completion, and failures.
6. Report the result accurately.

Use deterministic code for safety-critical checks, motion constraints, command validation, and execution-state management.

Never rely on an LLM as the sole authority for coordinates, motor limits, emergency behavior, or physical safety.

Do not claim that the planner has completed a task solely because it generated a command.

## 10. Inventory and Shelf Configuration

Design inventory and shelf-assignment functionality to be configurable rather than dependent on hardcoded assumptions.

Where appropriate:

- Maintain a validated mapping between detected object classes and shelf destinations.
- Keep class names consistent with the trained model.
- Validate shelf identifiers and allowed destinations on the backend.
- Separate detection results from confirmed inventory changes.
- Track task and inventory state consistently.
- Prevent duplicate detections from unintentionally creating duplicate inventory events.
- Record successful, failed, and uncertain operations.
- Use persistent storage if required by the actual application.
- Avoid silently assuming that an object was picked, placed, or stored just because it was detected.

Do not change the existing inventory semantics until they have been inspected and documented.

## 11. Remote Access and Security

The target is remote access across different networks without making the developer's laptop the server and without hosting the warehouse application on a cloud VM.

Cloudflare Tunnel is the preferred proposed approach.

Expected architecture:

- The Jetson runs the application locally.
- A tunnel client on the Jetson establishes an outbound connection to Cloudflare.
- An authorized remote browser accesses the dashboard through HTTPS.
- Requests are forwarded to the Jetson's local application.
- AI inference, task planning, inventory logic, and serial communication remain on the Jetson.

Validate compatibility with the Jetson operating system and the application's networking requirements before deployment.

Security requirements:

- Protect the dashboard and sensitive API endpoints with authentication.
- Enforce authorization on the backend, not merely by hiding frontend controls.
- Protect WebSocket connections and validate access to each privileged operation.
- Apply server-side validation to every movement or task request.
- Keep the serial interface inaccessible directly from the public internet.
- Use HTTPS and appropriate access controls.
- Do not expose unauthenticated gantry controls through a public hostname.
- Store secrets outside source code and rotate credentials that were exposed.
- Do not log passwords, tokens, or other sensitive values.
- Test access from a genuinely separate network, such as mobile data.

A tunnel does not replace application authentication or physical safety controls.

The Jetson must remain powered on and connected to the internet for remote access. Plan for internet loss, tunnel failure, and application restart behavior.

## 12. Physical Safety

Hardware safety takes priority over convenience and automation.

- Do not bypass existing interlocks, limit switches, sensor checks, or driver protections.
- Establish valid operating limits and safe startup behavior from the real hardware configuration.
- Validate coordinates and destinations before issuing motion commands.
- Define safe handling of timeouts, unexpected responses, communication loss, and controller restarts.
- Never assume a software stop is equivalent to a certified physical emergency stop.
- Retain or implement an appropriate physical emergency-stop mechanism for the actual machine.
- Do not introduce unverified autonomous movement or unattended recovery behavior.
- Require supervised, controlled testing when changing motor-control behavior.

Do not invent hardware safety capabilities that have not been confirmed.

## 13. Secrets and Repository Hygiene

Inspect existing source and configuration for embedded credentials before deployment.

If real credentials have been exposed:

- Recommend revoking or rotating them promptly.
- Remove secrets from the active source and move configuration to appropriate environment variables or a secret-management mechanism.
- Check whether secrets were committed to repository history.
- If necessary, plan history cleanup after preserving a backup and coordinating with the repository owner.
- Never reproduce the secret values in reports, documentation, patches, or logs.

Do not initialize, reset, or rewrite Git history without checking the current repository state and obtaining appropriate approval.

If the project has no Git repository, recommend creating a backup and establishing version control before substantial changes. Do not claim a baseline commit exists until it has actually been created.

## 14. Testing and Verification

Testing must be proportional to the risk of the change.

Use the following progression:

1. Static inspection and syntax checks.
2. Unit tests with mocks and simulated hardware responses.
3. Backend and API integration tests.
4. WebSocket and frontend regression tests.
5. Simulated serial-controller tests.
6. Supervised hardware tests using safe, controlled movements.
7. Jetson deployment and resource testing.
8. Remote-access, authentication, and failure-recovery testing.

Test important failure scenarios, including:

- Camera unavailable.
- Model missing or unable to load.
- Arduino disconnected.
- Malformed serial response.
- Task timeout or uncertain completion.
- Duplicate task submission.
- Backend or container restart.
- Internet or tunnel disconnection.
- Unauthorized API or WebSocket access.
- Invalid object class or shelf destination.

Do not report a test as passing unless it was actually run and its result observed. Distinguish mocked tests from tests on physical hardware.

## 15. Development Workflow

For every requested change:

1. Inspect the relevant files and call sites.
2. Explain the existing behavior and intended change.
3. Identify compatibility, safety, and regression risks.
4. Propose the smallest suitable implementation.
5. Obtain approval for destructive operations, major rewrites, or changes to hardware behavior.
6. Implement the change in focused steps.
7. Run relevant tests and report actual results.
8. Summarize changed files, assumptions, remaining risks, and manual verification steps.

Do not overwrite files wholesale when a targeted patch is sufficient.

Do not delete, rename, reorganize, or regenerate project assets without a clear need and approval.

Do not install major dependencies, change the frontend framework, replace the model, or alter the Arduino protocol as an incidental part of another task.

Ask for clarification when essential facts about hardware, firmware, the existing frontend, or the desired behavior cannot be established safely.

## 16. Documentation and Status Reporting

Maintain a clear distinction between:

- Implemented and verified.
- Implemented but not yet verified.
- Partially implemented.
- Planned.
- Blocked by missing source code, hardware access, or compatibility.
- Unknown.

Keep architecture and setup documentation consistent with the actual code.

Document serial protocols only from verified source or measurements. Document deployment instructions for the actual Jetson environment, not just the development laptop.

At the end of each significant task, report:

- What changed.
- Why it changed.
- Files affected.
- Tests run and their actual outcomes.
- Hardware tests performed or still required.
- Security or compatibility concerns.
- The recommended next step.

## 17. Initial Task

Begin with a read-only repository audit.

Do not edit, delete, create, or reorganize files during the initial audit.

Return:

1. The actual directory structure and application entry points.
2. The confirmed frontend implementation, including whether Three.js and the expected digital-twin assets exist.
3. The backend API and WebSocket contracts.
4. The YOLO inference and model-loading implementation.
5. The available Arduino firmware, serial protocol, bridge code, and sensor integrations.
6. Existing Docker configuration, dependencies, and Jetson compatibility concerns.
7. Embedded-secret risks and configuration problems, without printing secret values.
8. The differences between the current implementation and the target architecture in this document.
9. A prioritized, incremental migration plan.

Wait for approval before implementing the migration.
