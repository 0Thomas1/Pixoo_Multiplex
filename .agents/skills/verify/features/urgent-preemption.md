# Urgent preemption

Urgent preemption lets an authorized client interrupt an active frame's display sleep timer immediately, render a high-priority alert for its duration, and resume carousel rotation cleanly.

## Sub-features

- `urgent-reject-unauth` rejects `urgent: true` requests without a valid `X-API-Key` with HTTP `403`.
- `urgent-preempt-sleep` wakes the active carousel sleep early and renders the urgent frame before the interrupted frame's duration elapses.
- `urgent-resume-carousel` returns to normal carousel scheduling after the urgent frame finishes.

## How to get to it (user POV)

- Send `POST /api/v1/request` with `"urgent": true` and header `X-API-Key: <API_KEY>`.
- Call `PixooClient(..., api_key=...).clear()...push(duration=..., urgent=True)`.

## Driving it with curl and PixooClient

Preconditions:

- Isolated server launched with `pixoo-verify.sh launch --run-id <RUN_ID>` and `env.sh` sourced.
- `pixoo-verify.sh doctor --run-id <RUN_ID>` reports `DOCTOR OK`.

- **Reject unauthenticated urgent request.** Send an urgent frame without `X-API-Key`. Run:
  ```bash
  curl -s -w '\nHTTP_CODE=%{http_code}\n' -X POST "$API_URL/request" \
    -H "Content-Type: application/json" \
    -d '{"app_id":"doorbell","duration":1,"urgent":true,"functions":[{"name":"clear"},{"name":"push"}]}' \
    | tee "$EVIDENCE_DIR/urgent-unauth.txt"
  ```
  HTTP code is `403` and body contains `"Urgent requests require API key"`.
- **Start a long-duration carousel frame.** Enqueue a 15-second frame for `ambient_app` and wait 1 second so the worker enters its 15-second sleep. Run:
  ```bash
  curl -sf -X POST "$API_URL/request" -H "Content-Type: application/json" \
    -d '{"app_id":"ambient_app","duration":15,"functions":[{"name":"clear"},{"name":"push"}]}' \
    | tee "$EVIDENCE_DIR/urgent-ambient.json"
  sleep 1
  ```
  `$LOG_FILE` shows `[ambient_app] Rendered simulated frame (duration=15s, functions=2)`.
- **Preempt with authorized urgent frame via PixooClient.** Push a 1-second urgent alert and measure elapsed time until it appears in `$LOG_FILE`. Run:
  ```bash
  ./.venv/bin/python -c '
  import os, time, json
  from src.client import PixooClient
  c = PixooClient("doorbell_app", "127.0.0.1", int(os.environ["PORT"]), api_key=os.environ["API_KEY"])
  t0 = time.monotonic()
  res = c.clear().fill_rgb(255, 0, 0).draw_text("ALERT", 4, 24, 255, 255, 255).push(duration=1, urgent=True)
  assert res.success and res.status_code == 200
  log_file = os.environ["LOG_FILE"]
  found = False
  while time.monotonic() - t0 < 5.0:
      if "[doorbell_app] Rendered simulated frame" in open(log_file).read():
          found = True
          break
      time.sleep(0.1)
  elapsed = round(time.monotonic() - t0, 2)
  print(json.dumps({"enqueued": res.data, "rendered": found, "elapsed_sec": elapsed}))
  assert found and elapsed < 4.0, f"Preemption too slow or missing: found={found}, elapsed={elapsed}s"
  ' | tee "$EVIDENCE_DIR/urgent-preempt.json"
  ```
  Exit code `0`, `"rendered": true`, and `"elapsed_sec"` is well under the 15-second ambient frame duration (typically `< 1s`).
- **Verify urgent queue drained.** Wait 1.5 seconds (`sleep 1.5`), then run `curl -sf "$API_URL/status" | tee "$EVIDENCE_DIR/urgent-after.json"`. `"urgent_queue_size"` is `0`.

## Gotchas

- Urgent frames themselves sleep with `interruptable=False`; a second urgent frame waits for the first urgent frame's duration to finish.
- Always omit `is_admin` in raw HTTP payloads and rely on the `X-API-Key` header, matching normal client behavior.
