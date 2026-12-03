# Pixoo Multiplex

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-009688.svg?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![Pydantic v2](https://img.shields.io/badge/pydantic-v2-e92063.svg?logo=pydantic&logoColor=white)](https://docs.pydantic.dev/)
[![Hardware](https://img.shields.io/badge/hardware-Divoom%20Pixoo%2064-orange.svg)](https://www.divoom.com)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-passing-brightgreen.svg)]()

> A FastAPI display server and multiplexer for the 64x64 Divoom Pixoo 64 LED display. Enables multiple applications, home automations, and scripts to share a single display through round-robin carousel scheduling, manual channel locking, urgent alert preemption, and a built-in live browser preview.

---

## Quickstart

```bash
# 1. Clone & setup
git clone https://github.com/0Thomas1/Pixoo_Multiplex.git
cd Pixoo_Multiplex
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 2. Run the self-contained simulated demo (no physical device required)
python examples/simulated_demo.py
```

---

## Why Pixoo Multiplex?

The Divoom Pixoo 64 is a popular display for homelabs and desktop dashboards, but its local HTTP WebAPI (`http://<device-ip>/post`) is **single-tenant and unbuffered**:

| Native Pixoo 64 WebAPI Limitation | How Pixoo Multiplex Solves It |
|---|---|
| **No Multi-Source Support**: Multiple apps sending draw calls interleave and tear pixels. | **Virtual Channels**: Each app dynamically registers on its first push with an isolated bounded queue (`maxsize=100`, drop-oldest) or latest-frame-wins (`replace=True`). |
| **No Scheduling**: Last HTTP request wins; no native app rotation or display duration. | **Fair Carousel**: Round-robins across active apps based on requested duration (`0`–`3600`s), skips idle queues without stalling, and auto-prunes inactive apps. |
| **No Preemption**: Can't show urgent alerts (doorbells, alarms) without killing background scripts. | **Instant Preemption**: Priority alerts interrupt the active display immediately and advance the carousel on resume. |
| **Torn Frames**: Drawing happens command-by-command over the network. | **Atomic Frame Pushes**: `PixooClient` buffers commands locally and flushes a full frame under a serialized device execution lock. |
| **Requires Hardware for Dev**: Startup hangs if hardware is unreachable and offers no visual feedback offline. | **Hermetic Simulation & Live Preview**: Run headless without hardware or Tkinter windows, fast-fail on unreachable hardware, and inspect the 64x64 framebuffer at `/preview`. |

---

## Running the Server

### Configuration

Copy `.env.example` to `.env` (`cp .env.example .env`) and edit it to configure connection, scheduling, and security settings:

| Variable | Default | Description |
|---|---|---|
| `PIXOO_IP` | `None` | Device IP address on LAN. If unset and `PIXOO_SIMULATED=false`, auto-discovers via Divoom's LAN discovery service (`app.divoom-gz.com`) and probes the device. |
| `PIXOO_SIMULATED` | `false` | When `true`, runs in headless simulation mode without physical hardware or GUI windows. Also accepts aliases `SIMULATION`, `SIMULATED`, and `PIXOO_SIMULATION`. |
| `DEVICE_CONNECT_TIMEOUT` | `3.0` | Timeout in seconds when probing the Pixoo 64 HTTP endpoint at startup. If unreachable, the server starts in a disconnected state instead of hanging. |
| `DEVICE_AUTO_DISCOVER_FALLBACK` | `true` | When `true`, falls back to Divoom LAN auto-discovery if `PIXOO_IP` is unreachable at startup. |
| `API_KEY` | `None` | Secret key required for admin endpoints, urgent frames, and device controls (checked in constant time). If unset on the server, admin operations fail closed with `403`. |
| `MANUAL_MODE_TIMEOUT` | `30` | Inactivity timeout in seconds before manual mode auto-reverts to carousel (set to `0` to disable). |
| `APP_INACTIVITY_TIMEOUT` | `30` | Seconds before an idle or crashed app is purged from its queue and removed from the carousel (set to `0` to disable). |
| `CORS_ORIGINS` | `["*"]` | Allowed CORS origins list. |
| `LOG_LEVEL` | `"INFO"` | Logging verbosity level. |

### With Physical Hardware

```bash
./.venv/bin/python -m uvicorn src.main:app --port 8000 --reload
```

### Offline / Simulation Mode (No Hardware Needed)

Run completely offline with the headless simulator (no network discovery, no Tkinter GUI windows):

```bash
PIXOO_SIMULATED=true ./.venv/bin/python -m uvicorn src.main:app --port 8000 --reload
```

### Live Browser Preview

With the server running (in either simulated or physical mode), open:

- `http://localhost:8000/preview` for a pixelated 64x64 live display view and server status JSON (auto-refreshes every 500 ms).
- `http://localhost:8000/api/v1/frame.png?scale=8` for a raw nearest-neighbor scaled PNG snapshot (`scale` from `1` to `16`).

---

## Python Client (`PixooClient`)

`PixooClient(appid, host, port, api_key=None, timeout=5.0)` constructs a client instance. Fluent drawing methods (`clear`, `fill_rgb`, `draw_text`, and others) append to a local buffer and return `self`. Request-sending methods (`push`, `send`, `get_status`, `switch_channel`, `set_mode`, `disconnect`, `set_brightness`, `set_screen`, `reboot`, `set_channel`) return `ClientResult(success, status_code, data)` without raising on HTTP error responses.

### 1. Build and Push Frames Atomically

```python
from src.client import PixooClient

client = PixooClient("weather_app", "localhost", 8000)

# Chain commands into a local buffer, then push as one atomic frame.
# Pass replace=True for live dashboards so only the latest frame is kept.
client.clear().fill_rgb(12, 28, 30).draw_text("21.5 C", 12, 38, 0, 230, 255).push(duration=4, replace=True)
```

### 2. High-Priority Urgent Alerts (Preemption)

```python
admin = PixooClient("doorbell", "localhost", 8000, api_key="your-secret-key")

# Interrupts active display immediately for 3 seconds, then advances carousel
admin.clear().fill_rgb(255, 0, 0).draw_text("DOORBELL!", 6, 24, 255, 255, 255).push(duration=3, urgent=True)
```

### 3. Immediate Hardware and Mode Control

```python
admin = PixooClient("admin", "localhost", 8000, api_key="your-secret-key")

admin.set_brightness(50)                    # 0-100%, executes immediately without registering in carousel
admin.switch_channel("weather_app")         # Lock display to weather_app (Manual Mode)
admin.set_mode("carousel")                  # Resume round-robin rotation
```

### 4. Clean Disconnect & Context Manager

Unregister your app and purge all pending frames upon shutdown:

```python
# Explicit disconnect (clear_screen=True forces resetting to the clock face immediately, even if other apps remain;
# with clear_screen=False, the clock face is still restored once no apps remain)
client.disconnect(clear_screen=True)

# Or use as a context manager (auto-disconnects on block exit)
with PixooClient("weather_app", "localhost", 8000) as client:
    client.clear().fill_rgb(0, 100, 0).push()
```

---

## Included Demos

```bash
# 1. Automated Simulated Demo (runs full workflow and tears down cleanly)
./.venv/bin/python examples/simulated_demo.py

# 2. Interactive Physical Demo (CAD/USD Exchange Rate & Temperature in °C)
# Requires the server running on localhost:8000 with API_KEY=test_key (or matching .env).
# Live keyboard controls: [C] Carousel, [1] CAD/USD, [2] Temp, [U] Urgent Alert, [Q] Quit (gracefully restores clock face)
./.venv/bin/python examples/physical_demo.py
```

---

## REST API Reference

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `GET` | `/health` | None | Liveness healthcheck (`{"status": "ok"}`). |
| `GET` | `/preview` | None | Browser-based live 64x64 preview and status inspector. |
| `GET` | `/api/v1/status` | None | Server status, `simulated`, `device_connected`, `device_ip`, display mode, active apps/channels, carousel order, and urgent queue size. |
| `GET` | `/api/v1/frame.png` | None | Latest rendered 64x64 framebuffer as a nearest-neighbor scaled PNG (`?scale=1..16`, default `8`). |
| `POST` | `/api/v1/request` | Optional `X-API-Key` | Enqueue an atomic frame (`duration` `0`–`3600`s, `replace: true` for latest-frame-wins). `urgent: true` requires `X-API-Key`. Authenticated all-admin payloads execute immediately. |
| `POST` | `/api/v1/device` | `X-API-Key` | Execute allowlisted device control commands immediately without registering in the carousel (`503` if disconnected, `502` on device error). |
| `POST` | `/api/v1/channel/switch` | `X-API-Key` | Lock display to a specific `app_id` in manual mode (auto-reverts to carousel after `MANUAL_MODE_TIMEOUT`s of inactivity). |
| `POST` | `/api/v1/mode/set` | `X-API-Key` | Set mode to `"carousel"` or `"manual"`. |
| `POST` | `/api/v1/channel/disconnect` | None | Purge pending frames and unregister app from carousel (accepts `clear_screen=true`). |

---

## Testing

```bash
# Unit test suite (runs offline without dev server)
./.venv/bin/pytest -v

# Integration tests (requires dev server running on localhost:8000 with API_KEY=test_key, e.g. via cp .env.example .env)
./.venv/bin/python tests/test_endpoints.py
./.venv/bin/python tests/test_channel_switch.py
./.venv/bin/python tests/test_mode.py
./.venv/bin/python tests/client_test.py
```

---

## Project Structure

```
src/
  main.py              # Application factory, lifespan, /health, and /preview
  router.py            # API routes (/status, /request, /device, /frame.png, /channel/*, /mode/set)
  models.py            # Pydantic schemas (PixooRequest, DeviceControlRequest, Function)
  client.py            # PixooClient with fluent buffering, replace mode, immediate controls, and disconnect
  commands.py          # Command allowlists (DRAWING_COMMANDS, DEVICE_CONTROL_COMMANDS)
  config.py            # Settings loader (PIXOO_IP, PIXOO_SIMULATED, API_KEY, device & scheduling timeouts)
  dependencies.py      # Dependency injection & constant-time API key verification
  services/
    channel_manager.py # Scheduling state machine, per-app queues, worker loop, preemption & pruning
    device.py          # PixooDevice hardware/simulator wrapper, HeadlessSimulator, LAN discovery, PNG render
examples/
  simulated_demo.py    # Self-contained automated demonstration
  physical_demo.py     # Interactive dual-app demonstration (CAD/USD & Temp C)
tests/
  test_device.py              # PixooDevice connect timeouts, fallback discovery, /device, /frame.png, /preview
  test_disconnect.py          # App disconnect, queue purge, & inactivity auto-prune verification
  test_carousel_scheduling.py # Fair carousel skipping, replace mode, urgent/disconnect edge cases, idle lease
  test_auth_standards.py      # 401/403 status codes, is_admin spoofing, duration validation
  test_urgent_preemption.py   # Urgent priority preemption verification
  test_client_buffering.py    # Client buffering & frame atomicity verification
  test_resilience.py          # Worker loop crash resilience verification
  test_simulation.py          # Simulation mode LAN bypass verification
  test_simulation_config.py   # Simulation env alias resolution & IP bypass verification
  test_health.py              # Root /health endpoint verification
docs/
  architecture.md      # Detailed system architecture
  api.md               # API reference & payload specifications
  development.md       # Developer guide
```

---

## License

MIT
