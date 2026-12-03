# Disconnect and inactivity pruning

Disconnect and inactivity pruning removes apps that shut down cleanly or stop sending frames, purges their queued frames, and prevents dead apps from stalling or cluttering the carousel.

## Sub-features

- `disconnect-http` unregisters an app and purges its pending frames via `POST /api/v1/channel/disconnect`.
- `disconnect-context-manager` disconnects automatically when exiting a `with PixooClient(...)` block.
- `inactivity-auto-prune` automatically disconnects an app that sends no frames for longer than `APP_INACTIVITY_TIMEOUT` seconds.

## How to get to it (user POV)

- Call `POST /api/v1/channel/disconnect?app_id=<id>&clear_screen=<true|false>`.
- Call `client.disconnect(clear_screen=...)` or use `with PixooClient(...) as client:`.
- Stop sending frames from a registered app and wait longer than `APP_INACTIVITY_TIMEOUT`.

## Driving it with curl and PixooClient

Preconditions:

- Launch with a short inactivity timeout: `pixoo-verify.sh launch --run-id <RUN_ID> --inactivity-timeout 2` and source `env.sh`.
- `pixoo-verify.sh doctor --run-id <RUN_ID>` reports `DOCTOR OK`.

- **Disconnect via HTTP with pending frames.** Enqueue 3 frames for `temp_app` (long duration so frames remain queued) and immediately disconnect it. Run:
  ```bash
  for i in 1 2 3; do
    curl -sf -X POST "$API_URL/request" -H "Content-Type: application/json" \
      -d '{"app_id":"temp_app","duration":10,"functions":[{"name":"clear"},{"name":"push"}]}' >/dev/null
  done
  curl -sf -w '\nHTTP_CODE=%{http_code}\n' -X POST \
    "$API_URL/channel/disconnect?app_id=temp_app&clear_screen=false" \
    | tee "$EVIDENCE_DIR/disconnect-http.txt"
  curl -sf "$API_URL/status" | tee "$EVIDENCE_DIR/disconnect-http-status.json"
  ```
  HTTP code is `200`, response shows `"status":"disconnected"`, `"app_id":"temp_app"`, `"remaining_apps":[]`, and `/status` no longer lists `temp_app`.
- **Disconnect via PixooClient context manager.** Run:
  ```bash
  ./.venv/bin/python -c '
  import os, json, requests
  from src.client import PixooClient
  with PixooClient("ctx_app", "127.0.0.1", int(os.environ["PORT"])) as c:
      c.clear().draw_text("HI", 0, 0, 255, 255, 255).push(duration=1)
      mid = c.get_status().data
  after = requests.get(os.environ["API_URL"] + "/status").json()
  print(json.dumps({"during": mid["carousel"], "after": after["carousel"]}))
  assert "ctx_app" in mid["carousel"] and "ctx_app" not in after["carousel"]
  ' | tee "$EVIDENCE_DIR/disconnect-ctx.json"
  ```
  Exit code `0`, `"during"` contains `"ctx_app"`, and `"after"` is `[]`.
- **Verify inactivity auto-pruning.** Enqueue a 1-second frame for `stale_app` and wait past `APP_INACTIVITY_TIMEOUT` (2s). Run:
  ```bash
  curl -sf -X POST "$API_URL/request" -H "Content-Type: application/json" \
    -d '{"app_id":"stale_app","duration":1,"functions":[{"name":"clear"},{"name":"push"}]}' >/dev/null
  sleep 3.5
  curl -sf "$API_URL/status" | tee "$EVIDENCE_DIR/disconnect-pruned-status.json"
  grep "Auto-disconnecting" "$LOG_FILE" | tee "$EVIDENCE_DIR/disconnect-pruned.log"
  ```
  `/status` shows `"carousel":[]`, `"apps":[]`, and `$LOG_FILE` contains `App 'stale_app' inactive for >2s. Auto-disconnecting.`.

## Gotchas

- `POST /api/v1/channel/disconnect` does not require `X-API-Key`.
- If the disconnected app was locked in manual mode, disconnecting it also resets `mode` to `"carousel"` and `manual_app` to `null`.
- Default `APP_INACTIVITY_TIMEOUT` is `30` seconds; pass `--inactivity-timeout 2` to `pixoo-verify.sh launch` to avoid waiting 30+ seconds.
