# Preview, immediate device controls, and latest-frame replacement

Live preview exposes the latest rendered 64x64 RGB framebuffer as a PNG and HTML page, immediate device controls execute hardware commands without polluting the carousel, and latest-frame replacement discards older pending frames for live apps.

## Sub-features

- `device-immediate-control` executes allowlisted device control commands via `POST /api/v1/device` (requiring `X-API-Key`) without registering in `carousel`, returning `503` when disconnected and `502` on device error.
- `carousel-replace-latest` discards older pending frames when `replace: true` is passed to `POST /api/v1/request` or `PixooClient.push(replace=True)`.
- `preview-frame-png` returns the rendered 64x64 framebuffer as `image/png` at `GET /api/v1/frame.png?scale=<1..16>`.
- `preview-html` serves the auto-refreshing browser preview page at `GET /preview`.

## How to get to it (user POV)

- Call `POST /api/v1/device` with `X-API-Key: <API_KEY>` and a `functions` list of device control commands.
- Push live frames with `PixooClient.push(duration=..., replace=True)` or `"replace": true` in `POST /api/v1/request`.
- Open `GET /preview` in a browser or fetch `GET /api/v1/frame.png?scale=8`.
- Inspect `"device_connected"` and `"device_ip"` in `GET /api/v1/status`.

## Driving it with curl and PixooClient

Preconditions:

- Isolated server launched with `pixoo-verify.sh launch --run-id <RUN_ID>` and `env.sh` sourced.
- `pixoo-verify.sh doctor --run-id <RUN_ID>` reports `DOCTOR OK`.

- **Immediate device control.** Run:
  ```bash
  curl -sf -X POST "$API_URL/device" -H "Content-Type: application/json" -H "X-API-Key: $API_KEY" \
    -d '{"app_id":"cli_admin","functions":[{"name":"set_brightness","args":[65]}]}' \
    | tee "$EVIDENCE_DIR/device-control.json"
  curl -sf "$API_URL/status" | tee "$EVIDENCE_DIR/status-after-device.json"
  ```
  Response is `{"status":"executed","app_id":"cli_admin","functions_len":1}` and `/status` shows `"carousel":[]`, `"apps":[]`, `"device_connected":true`.
- **Replace mode + PNG pixel verification.** Push 3 frames with `replace=True` and verify `/api/v1/frame.png?scale=1` matches the final frame's RGB pixels. Run:
  ```bash
  ./.venv/bin/python -c '
  import io, os, time, requests
  from PIL import Image
  from src.client import PixooClient
  c = PixooClient("preview_live", "127.0.0.1", int(os.environ["PORT"]))
  c.fill_rgb(1, 2, 3).push(duration=1, replace=True)
  c.fill_rgb(4, 5, 6).push(duration=1, replace=True)
  assert c.fill_rgb(10, 200, 30).draw_pixel(5, 7, 255, 0, 128).push(duration=1, replace=True).success
  for _ in range(30):
      r = requests.get(os.environ["API_URL"] + "/frame.png?scale=1", timeout=2)
      img = Image.open(io.BytesIO(r.content))
      if img.getpixel((0, 0)) == (10, 200, 30) and img.getpixel((5, 7)) == (255, 0, 128):
          open(os.environ["EVIDENCE_DIR"] + "/frame.png", "wb").write(r.content)
          break
      time.sleep(0.1)
  else:
      raise AssertionError("Rendered pixels did not match")
  '
  ```
  Exit code `0` and `$EVIDENCE_DIR/frame.png` is a valid `64x64` PNG with `(0,0)=(10,200,30)` and `(5,7)=(255,0,128)`.
- **Browser preview page.** Run `curl -sf "$BASE_URL/preview" | tee "$EVIDENCE_DIR/preview.html" | grep -q "/api/v1/frame.png"`. Exit code `0` and HTML references both `/api/v1/frame.png` and `/api/v1/status`.

## Gotchas

- `GET /api/v1/frame.png` rejects `scale < 1` or `scale > 16` with HTTP `422`.
- `POST /api/v1/device` returns HTTP `400` if any command is not in `DEVICE_CONTROL_COMMANDS`, `401` on invalid/missing key, `503` when `device_connected` is `false`, and `502` if hardware execution raises an error.
