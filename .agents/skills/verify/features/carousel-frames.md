# Carousel frames

Carousel frames lets multiple independent client apps submit atomic drawing frames over HTTP or `PixooClient`, register automatically in the carousel, and rotate fairly on the display for each frame's requested duration.

## Sub-features

- `carousel-http-enqueue` registers a new app and enqueues an atomic drawing frame via `POST /api/v1/request`.
- `carousel-client-buffer` buffers drawing calls locally in `PixooClient` and flushes them as one atomic `PixooRequest` via `push()`.
- `carousel-round-robin` renders frames from multiple registered apps in round-robin order in the background worker loop.

## How to get to it (user POV)

- Send a JSON `PixooRequest` containing drawing commands to `POST /api/v1/request`.
- Use `PixooClient(appid, host, port)` chaining drawing methods (`.clear().fill_rgb(...).draw_text(...)`) and calling `.push(duration=...)`.
- Inspect active apps and rotation order with `GET /api/v1/status` or `client.get_status()`.

## Driving it with curl and PixooClient

Preconditions:

- Isolated server launched with `pixoo-verify.sh launch --run-id <RUN_ID>` and `env.sh` sourced.
- `pixoo-verify.sh doctor --run-id <RUN_ID>` reports `DOCTOR OK`.
- `GET $API_URL/status` shows `"apps": []` and `"mode": "carousel"`.

- **Capture baseline status.** Run `curl -sf "$API_URL/status" | tee "$EVIDENCE_DIR/carousel-before.json"`. Output shows `"status":"running"`, `"mode":"carousel"`, and `"carousel":[]`.
- **Submit frame via HTTP.** Enqueue a 1-second frame for `clock_app`. Run:
  ```bash
  curl -sf -w '\nHTTP_CODE=%{http_code}\n' -X POST "$API_URL/request" \
    -H "Content-Type: application/json" \
    -d '{"app_id":"clock_app","duration":1,"functions":[{"name":"clear"},{"name":"draw_text_at_location_rgb","args":["12:00",10,24,255,255,255]},{"name":"push"}]}' \
    | tee "$EVIDENCE_DIR/carousel-http-enqueue.txt"
  ```
  HTTP code is `200` and JSON contains `"status":"request added to queue"`, `"app_id":"clock_app"`, `"functions_len":3`.
- **Submit atomic frame via PixooClient.** Buffer and push a 1-second frame for `weather_app`. Run:
  ```bash
  ./.venv/bin/python -c '
  import os, json
  from src.client import PixooClient
  c = PixooClient("weather_app", "127.0.0.1", int(os.environ["PORT"]))
  res = c.clear().fill_rgb(0, 80, 0).draw_text("72F", 8, 24, 255, 255, 0).push(duration=1)
  print(json.dumps({"success": res.success, "status_code": res.status_code, "data": res.data}))
  assert res.success and res.status_code == 200 and res.data["functions_len"] == 4
  ' | tee "$EVIDENCE_DIR/carousel-client-push.json"
  ```
  Exit code `0`, `"status_code": 200`, and `"functions_len": 4` (3 buffered drawing calls + automatic `push`).
- **Verify carousel state.** Run `curl -sf "$API_URL/status" | tee "$EVIDENCE_DIR/carousel-after.json"`. Both `"clock_app"` and `"weather_app"` appear in `"apps"` and `"carousel"`.
- **Verify worker rendering.** Wait 3 seconds (`sleep 3`), then run:
  ```bash
  grep "Rendered simulated frame" "$LOG_FILE" | tee "$EVIDENCE_DIR/carousel-render.log"
  ```
  Both `[clock_app] Rendered simulated frame (duration=1s, functions=3)` and `[weather_app] Rendered simulated frame (duration=1s, functions=4)` appear in `$EVIDENCE_DIR/carousel-render.log`.

## Gotchas

- `POST /api/v1/request` returns `200` as soon as the frame is enqueued; it does not wait for the worker loop to render it. Always check `$LOG_FILE` after waiting for frame duration.
- `PixooClient.push()` appends `"push"` automatically; raw HTTP requests must include `{"name": "push"}` explicitly if testing the full draw-and-push sequence.
- Sending an empty `functions: []` list fails Pydantic validation with HTTP `422`.
