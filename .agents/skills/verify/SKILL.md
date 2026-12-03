---
name: verify
description: Launches an isolated headless Pixoo Multiplex server (FastAPI HTTP API and PixooClient Python client), runs a read-only doctor check, drives real user journeys (carousel frames, urgent preemption, manual mode switching, disconnect/prune, and API key auth), captures surviving proof artifacts, and cleans up cleanly. Use whenever proving a behavior change or verifying Pixoo Multiplex end to end.
---

# Verify Pixoo Multiplex

Drive the real FastAPI service (`src.main:app`) and `PixooClient` (`src/client.py`) against an isolated, headless simulated instance (`PIXOO_SIMULATED=true`). Read the [feature map](features/README.md) before driving a feature, then follow the matching feature recipe.

## Isolation and Simulated-Mode Boundary

- **Side-by-side instances:** Safe in `PIXOO_SIMULATED=true` mode when each run uses a distinct port and `--run-id`. Never drive an existing `:8000` dev server that you did not launch.
- **Physical hardware warning:** Never run verification with `PIXOO_SIMULATED=false` unless the user explicitly asks to test against physical hardware; two instances cannot safely share one physical Pixoo64.
- **What `PIXOO_SIMULATED=true` actually skips (verified in `src/services/channel_manager.py`):** patches `pixoo.objects.pixoo.Simulator = HeadlessSimulator` (no Tkinter GUI window) and forces `target_ip = "127.0.0.1"` (no LAN ARP/UDP discovery and no physical device HTTP traffic). The real FastAPI routes, Pydantic models, `ChannelManager` queues, `worker_loop()`, `sleep_interruptible()`, allowlist dispatch, and `send_to_pixoo()` all execute normally and log `[app_id] Rendered simulated frame (duration=...s, functions=...)`.

## Launch

Start an isolated simulated server on a free loopback port using the bundled helper:

```bash
.agents/skills/verify/scripts/pixoo-verify.sh launch --run-id <RUN_ID>
```

Optional flags:
- `--port <PORT>`: bind a specific port (default: ephemeral free port on `127.0.0.1`).
- `--api-key <KEY>`: set `API_KEY` (default: `verify-secret-key`).
- `--no-api-key`: launch with empty `API_KEY` to verify fail-closed `403` behavior.
- `--manual-timeout <SEC>`: set `MANUAL_MODE_TIMEOUT` (default: `30`).
- `--inactivity-timeout <SEC>`: set `APP_INACTIVITY_TIMEOUT` (default: `30`; pass `0` to disable auto-pruning during runs that are not testing inactivity pruning so host sleep or wall-clock jumps cannot disconnect test apps mid-run).

Load the instance's variables into your shell:

```bash
source "/tmp/pixoo-verify-run-<RUN_ID>/env.sh"
```

This exports `RUN_ID`, `PORT`, `BASE_URL`, `API_URL`, `API_KEY`, `SERVER_PID`, `RUN_DIR`, `EVIDENCE_DIR`, and `LOG_FILE`.

**Ready means all three hold** (the helper waits for all three before returning):
1. `GET $BASE_URL/health` returns HTTP `200` with `{"status":"ok"}`.
2. `GET $API_URL/status` returns HTTP `200` with `"status":"running"` and `"simulated":true`.
3. `$LOG_FILE` contains `Worker loop started in SIMULATED mode`.

Underlying command run by the helper (from repo root, overriding any local `.env`):

```bash
PIXOO_SIMULATED=true PIXOO_IP=127.0.0.1 API_KEY=verify-secret-key LOG_LEVEL=INFO \
  ./.venv/bin/python -m uvicorn src.main:app --host 127.0.0.1 --port <PORT>
```

## Doctor

Run this read-only health check first (and whenever anything looks unexpected):

```bash
.agents/skills/verify/scripts/pixoo-verify.sh doctor --run-id <RUN_ID>
```

Doctor verifies, without mutating display state:
1. `SERVER_PID` is alive.
2. `PORT` is owned by `SERVER_PID` (via `lsof`).
3. `GET $BASE_URL/health` returns `{"status":"ok"}`.
4. `GET $API_URL/status` returns `"status":"running"` and `"simulated":true`.
5. `$LOG_FILE` confirms `Worker loop started in SIMULATED mode`.
6. Auth probe: `POST $API_URL/mode/set?mode=__doctor_probe__` returns `400` with `X-API-Key: $API_KEY` (or `403` when launched with `--no-api-key`), proving `verify_api_key` matches our configuration without changing `mode`.

## Drive

Drive both real user surfaces against the launched instance:

- **HTTP API (`curl`):**
  - `GET $API_URL/status`
  - `POST $API_URL/request` (JSON `PixooRequest`, optional `-H "X-API-Key: $API_KEY"`)
  - `POST $API_URL/channel/switch?app_id=<id>` (requires `X-API-Key`)
  - `POST $API_URL/mode/set?mode=<carousel|manual>` (requires `X-API-Key`)
  - `POST $API_URL/channel/disconnect?app_id=<id>&clear_screen=<true|false>`
- **Python client (`PixooClient` via `./.venv/bin/python`):**
  - `PixooClient(appid, "127.0.0.1", int(PORT), api_key=API_KEY)`
  - Fluent buffered frames: `.clear().fill_rgb(...).draw_text(...).push(duration=..., urgent=...)`
  - Immediate admin commands: `.set_brightness(...)`, `.set_screen(...)`, etc.
  - Lifecycle: `.disconnect(clear_screen=...)` or `with PixooClient(...) as client:`

Use the exact recipes in [features/README.md](features/README.md) rather than inventing ad-hoc calls.

## Evidence

Store all proof artifacts in `$EVIDENCE_DIR` (`/tmp/pixoo-verify-evidence/<RUN_ID>/`).

Proof standards:
- Exercise the real HTTP API and/or `PixooClient`, never internal `ChannelManager` setters or test-only shortcuts.
- Capture both the action response (HTTP status code + JSON body) and the resulting state (`GET $API_URL/status` before and after).
- Verify background worker side effects in `$LOG_FILE` (for example, `[app_id] Rendered simulated frame`, auto-disconnect messages, or manual lease expiration logs) — an HTTP `200` on `/request` only proves enqueuing, not rendering.
- `PIXOO_SIMULATED=true` skips HTTP calls inside `pixoo`; to prove physical driver error paths (`502`/`503` on `/api/v1/device`, `validate_connection()` failures, or request timeouts), run against a local loopback HTTP server speaking the Pixoo `/post` JSON protocol rather than simulated mode alone.
- Record which feature ID and entry point produced each artifact.

Suggested artifact layout inside `$EVIDENCE_DIR`:
- `server.log` — full uvicorn + `ChannelManager` log (created automatically by `launch`).
- `<feature>-<step>.json` — captured HTTP response bodies and `/status` snapshots.
- `<feature>-summary.txt` — command outputs, HTTP status codes, and log excerpts.

## Cleanup

Tear down only the instance you started:

```bash
.agents/skills/verify/scripts/pixoo-verify.sh stop --run-id <RUN_ID>
```

- Kills only `SERVER_PID` recorded in `/tmp/pixoo-verify-run-<RUN_ID>/server.pid` (`SIGTERM`, then `SIGKILL` after 5s). Never run `pkill uvicorn` or kill by process name.
- Deletes scratch runtime state (`/tmp/pixoo-verify-run-<RUN_ID>/`).
- **Preserves `$EVIDENCE_DIR`** (`/tmp/pixoo-verify-evidence/<RUN_ID>/`). Always confirm `$EVIDENCE_DIR` and its files still exist after running `stop`.

## Helpers

| Helper | Purpose | Invocation |
| --- | --- | --- |
| [pixoo-verify.sh](scripts/pixoo-verify.sh) | Launch isolated simulated server, run read-only doctor check, stop server while keeping evidence | `.agents/skills/verify/scripts/pixoo-verify.sh {launch\|doctor\|stop} --run-id <RUN_ID> [flags]` |
