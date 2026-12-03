# Pixoo Multiplex verification map

This directory is the maintained source for verifying the user-facing behavior of Pixoo Multiplex. Read this index before driving the app, then follow the matching feature file as the recipe.

## Baseline preconditions

- Launch an isolated simulated server with `.agents/skills/verify/scripts/pixoo-verify.sh launch --run-id <RUN_ID>` and `source /tmp/pixoo-verify-run-<RUN_ID>/env.sh`.
- Run `.agents/skills/verify/scripts/pixoo-verify.sh doctor --run-id <RUN_ID>` and require `DOCTOR OK` with `simulated: true` and valid auth.
- Start from an empty carousel (`"apps": []`, `"carousel": []`, `"mode": "carousel"`).
- Never drive a server on `:8000` (or any other port) that was not launched by this verification run.

## Driving conventions

- Start every recipe from the baseline state unless its preconditions specify launch flags (such as `--no-api-key`, `--manual-timeout`, or `--inactivity-timeout`).
- Drive both real user surfaces when listed: raw HTTP (`curl`) and the Python client (`PixooClient` via `./.venv/bin/python`).
- Save HTTP responses and `/status` snapshots into `$EVIDENCE_DIR` (`/tmp/pixoo-verify-evidence/<RUN_ID>/`).
- Always verify worker-loop execution in `$LOG_FILE` (`$EVIDENCE_DIR/server.log`), not only the HTTP enqueue response.
- Do not remove `$EVIDENCE_DIR` during cleanup; run `pixoo-verify.sh stop --run-id <RUN_ID>` when done.

## Proof and skip reporting

- Capture both the action (HTTP status code + response JSON, or `PixooClient` `ClientResult`) and the resulting state (`GET $API_URL/status` and matching lines in `$LOG_FILE`).
- Record the feature ID and entry point used with every artifact.
- Report an unreachable path with the attempted command and the unmet precondition.
- Do not report a skipped entry point as verified through a different path.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the user-visible behavior. It then uses exactly four H2 sections in this order:

1. `Sub-features` lists short IDs with one line for each behavior.
2. `How to get to it (user POV)` lists every user entry point.
3. `Driving it with curl and PixooClient` starts with `Preconditions:` and uses labeled bullets pairing each user action with an exact command and observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

## Features

- [Carousel frames](./carousel-frames.md) covers atomic frame submission via HTTP and `PixooClient`, carousel registration, and round-robin rendering.
- [Urgent preemption](./urgent-preemption.md) covers API-key-gated urgent alerts interrupting an active frame's sleep timer and advancing the carousel.
- [Manual mode and channel switching](./mode-and-switch.md) covers locking the display to a single app, switching modes, and automatic lease expiration back to carousel.
- [Disconnect and inactivity pruning](./disconnect-and-prune.md) covers explicit HTTP disconnect, `PixooClient` context-manager disconnect, queue purging, and automatic inactivity pruning.
- [Auth and device control](./auth-and-device-control.md) covers `X-API-Key` enforcement (`401`/`403`), fail-closed startup without `API_KEY`, allowlisted device control commands, and unknown command rejection.
- [Preview, immediate device controls, and latest-frame replacement](./preview-and-device.md) covers `POST /api/v1/device`, `replace=True`, `device_connected`/`device_ip`, `GET /api/v1/frame.png`, and `GET /preview`.
