# Manual mode and channel switching

Manual mode lets an authenticated user lock the display onto a single registered app without stopping other apps, toggle back to carousel mode on demand, or let an idle manual lease expire automatically back to carousel.

## Sub-features

- `mode-switch-manual` locks the display onto an active `app_id` via `POST /api/v1/channel/switch` or `PixooClient.switch_channel()`.
- `mode-switch-unknown` returns HTTP `404` when switching to an `app_id` not registered in the carousel.
- `mode-set-carousel` returns the display to `"carousel"` mode and clears `manual_app` via `POST /api/v1/mode/set` or `PixooClient.set_mode()`.
- `mode-lease-expire` automatically reverts from `"manual"` to `"carousel"` after `MANUAL_MODE_TIMEOUT` seconds of inactivity on the locked app.

## How to get to it (user POV)

- Call `POST /api/v1/channel/switch?app_id=<id>` with header `X-API-Key: <API_KEY>`.
- Call `POST /api/v1/mode/set?mode=carousel` or `?mode=manual` with header `X-API-Key: <API_KEY>`.
- Use `PixooClient(..., api_key=...).switch_channel(app_id)` and `.set_mode(mode)`.

## Driving it with curl and PixooClient

Preconditions:

- For lease expiration, launch with a short manual timeout: `pixoo-verify.sh launch --run-id <RUN_ID> --manual-timeout 2` and source `env.sh`.
- `pixoo-verify.sh doctor --run-id <RUN_ID>` reports `DOCTOR OK`.

- **Register two apps.** Enqueue a 1-second frame each for `app_a` and `app_b`. Run:
  ```bash
  curl -sf -X POST "$API_URL/request" -H "Content-Type: application/json" \
    -d '{"app_id":"app_a","duration":1,"functions":[{"name":"clear"},{"name":"push"}]}' >/dev/null
  curl -sf -X POST "$API_URL/request" -H "Content-Type: application/json" \
    -d '{"app_id":"app_b","duration":1,"functions":[{"name":"clear"},{"name":"push"}]}' >/dev/null
  ```
  `GET $API_URL/status` lists both `app_a` and `app_b` in `"carousel"`.
- **Reject unknown app switch.** Run:
  ```bash
  curl -s -w '\nHTTP_CODE=%{http_code}\n' -X POST -H "X-API-Key: $API_KEY" \
    "$API_URL/channel/switch?app_id=does_not_exist" | tee "$EVIDENCE_DIR/mode-switch-404.txt"
  ```
  HTTP code is `404`.
- **Switch to manual mode on `app_b`.** Run:
  ```bash
  curl -sf -w '\nHTTP_CODE=%{http_code}\n' -X POST -H "X-API-Key: $API_KEY" \
    "$API_URL/channel/switch?app_id=app_b" | tee "$EVIDENCE_DIR/mode-switch-b.txt"
  curl -sf "$API_URL/status" | tee "$EVIDENCE_DIR/mode-status-manual.json"
  ```
  HTTP code is `200`, switch response has `"mode":"manual"` and `"app_id":"app_b"`, and `/status` confirms `"mode":"manual"` and `"manual_app":"app_b"`.
- **Explicitly restore carousel mode via PixooClient.** Run:
  ```bash
  ./.venv/bin/python -c '
  import os, json
  from src.client import PixooClient
  c = PixooClient("admin", "127.0.0.1", int(os.environ["PORT"]), api_key=os.environ["API_KEY"])
  res = c.set_mode("carousel")
  st = c.get_status()
  print(json.dumps({"set_mode": res.data, "status": st.data}))
  assert res.success and st.data["mode"] == "carousel" and st.data["manual_app"] is None
  ' | tee "$EVIDENCE_DIR/mode-restore-carousel.json"
  ```
  Exit code `0` and `/status` shows `"mode":"carousel"` and `"manual_app":null`.
- **Verify manual lease auto-revert.** Switch back to `app_b` and let its queue stay empty past `MANUAL_MODE_TIMEOUT` (2s). Run:
  ```bash
  curl -sf -X POST -H "X-API-Key: $API_KEY" "$API_URL/channel/switch?app_id=app_b" >/dev/null
  sleep 3.5
  curl -sf "$API_URL/status" | tee "$EVIDENCE_DIR/mode-lease-reverted.json"
  grep "Manual mode lease expired" "$LOG_FILE" | tee "$EVIDENCE_DIR/mode-lease-reverted.log"
  ```
  `/status` shows `"mode":"carousel"`, `"manual_app":null`, and `$LOG_FILE` contains `Manual mode lease expired for 'app_b'. Reverting to carousel.`.

## Gotchas

- Default `MANUAL_MODE_TIMEOUT` is `30` seconds; pass `--manual-timeout 2` to `pixoo-verify.sh launch` so lease-expiration proof finishes quickly.
- `POST /api/v1/channel/switch` and `POST /api/v1/mode/set` take query parameters (`?app_id=...`, `?mode=...`), not JSON bodies.
- Invalid mode values (anything other than `carousel` or `manual`) return HTTP `400`.
