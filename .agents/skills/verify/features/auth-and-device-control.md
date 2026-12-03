# Auth and device control

Auth and device control gates administrative endpoints and hardware control commands behind `X-API-Key`, fails closed with `403` when the server has no `API_KEY` configured, and restricts execution to the explicit command allowlist.

## Sub-features

- `auth-401-bad-key` returns HTTP `401` on admin endpoints when `X-API-Key` is missing or wrong while `API_KEY` is configured.
- `auth-403-device-cmd` returns HTTP `403` when an unauthenticated `POST /api/v1/request` includes a device control command (such as `set_brightness`).
- `auth-allow-device-cmd` executes allowlisted device control commands (such as `set_brightness`) when a valid `X-API-Key` is provided.
- `auth-fail-closed` returns HTTP `403` on admin endpoints when the server is launched without `API_KEY`.

## How to get to it (user POV)

- Call `POST /api/v1/mode/set`, `POST /api/v1/channel/switch`, or `POST /api/v1/request` (with device control commands) with or without `X-API-Key`.
- Call `PixooClient(..., api_key=...).set_brightness(60)`.

## Driving it with curl and PixooClient

Preconditions:

- First instance launched with `pixoo-verify.sh launch --run-id <RUN_ID>` (default `API_KEY=verify-secret-key`), `env.sh` sourced, and `doctor` passing.

- **Missing or invalid key returns 401.** Run:
  ```bash
  curl -s -w '\nHTTP_CODE=%{http_code}\n' -X POST "$API_URL/mode/set?mode=carousel" \
    | tee "$EVIDENCE_DIR/auth-missing-key.txt"
  curl -s -w '\nHTTP_CODE=%{http_code}\n' -X POST -H "X-API-Key: wrong-key" \
    "$API_URL/mode/set?mode=carousel" | tee "$EVIDENCE_DIR/auth-wrong-key.txt"
  ```
  Both responses return `HTTP_CODE=401`.
- **Unauthenticated device control returns 403.** Run:
  ```bash
  curl -s -w '\nHTTP_CODE=%{http_code}\n' -X POST "$API_URL/request" \
    -H "Content-Type: application/json" \
    -d '{"app_id":"ctrl_app","functions":[{"name":"set_brightness","args":[50]}]}' \
    | tee "$EVIDENCE_DIR/auth-device-403.txt"
  ```
  Response returns `HTTP_CODE=403` with `"Device control commands require API key"`.
- **Authenticated device control via PixooClient succeeds.** Run:
  ```bash
  ./.venv/bin/python -c '
  import os, json
  from src.client import PixooClient
  c = PixooClient("ctrl_app", "127.0.0.1", int(os.environ["PORT"]), api_key=os.environ["API_KEY"])
  res = c.set_brightness(60)
  print(json.dumps({"success": res.success, "status_code": res.status_code, "data": res.data}))
  assert res.success and res.status_code == 200
  ' | tee "$EVIDENCE_DIR/auth-device-200.json"
  sleep 1
  grep "set_brightness" "$LOG_FILE" | tee "$EVIDENCE_DIR/auth-device-render.log"
  ```
  HTTP status is `200` and `$LOG_FILE` shows `[ctrl_app] set_brightness(args=[60], kwargs={})`.
- **Fail-closed check without `API_KEY`.** Start a second isolated instance with `--no-api-key` and verify `403`. Run:
  ```bash
  .agents/skills/verify/scripts/pixoo-verify.sh launch --run-id "${RUN_ID}-nokey" --no-api-key
  .agents/skills/verify/scripts/pixoo-verify.sh doctor --run-id "${RUN_ID}-nokey" \
    | tee "$EVIDENCE_DIR/auth-fail-closed-doctor.txt"
  .agents/skills/verify/scripts/pixoo-verify.sh stop --run-id "${RUN_ID}-nokey"
  ```
  `doctor` reports `DOCTOR OK` with `auth: fail-closed (403, no API_KEY configured)`.

## Gotchas

- Because `src/main.py` calls `load_dotenv()`, a local `.env` with `API_KEY=...` will be picked up unless `API_KEY=""` is explicitly set in the process environment. Always use `pixoo-verify.sh launch --no-api-key` for fail-closed tests.
- Unknown command names sent to `POST /api/v1/request` are accepted at enqueue time and logged as `[app_id] Unknown function: <name>` by `send_to_pixoo()` rather than raising an HTTP error.
