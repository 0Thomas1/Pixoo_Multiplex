#!/usr/bin/env bash
set -euo pipefail

# Helper for launching, checking (doctor), and stopping an isolated
# Pixoo Multiplex verification instance in headless simulated mode.
#
# Usage:
#   pixoo-verify.sh launch [--run-id ID] [--port PORT] [--api-key KEY] [--manual-timeout SEC] [--inactivity-timeout SEC]
#   pixoo-verify.sh doctor --run-id ID
#   pixoo-verify.sh stop   --run-id ID

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"
VENV_PY="$REPO_ROOT/.venv/bin/python"

die() {
	echo "ERROR: $*" >&2
	exit 1
}

pick_free_port() {
	"$VENV_PY" -c '
import socket
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
    s.bind(("127.0.0.1", 0))
    print(s.getsockname()[1])
'
}

cmd="${1:-}"
shift || true

RUN_ID=""
PORT=""
API_KEY="verify-secret-key"
NO_API_KEY="false"
MANUAL_TIMEOUT="30"
INACTIVITY_TIMEOUT="30"

while [[ $# -gt 0 ]]; do
	case "$1" in
		--run-id) RUN_ID="$2"; shift 2 ;;
		--port) PORT="$2"; shift 2 ;;
		--api-key) API_KEY="$2"; shift 2 ;;
		--no-api-key) NO_API_KEY="true"; shift ;;
		--manual-timeout) MANUAL_TIMEOUT="$2"; shift 2 ;;
		--inactivity-timeout) INACTIVITY_TIMEOUT="$2"; shift 2 ;;
		*) die "Unknown flag: $1" ;;
	esac
done

case "$cmd" in
	launch)
		[[ -x "$VENV_PY" ]] || die "Python venv not found at $VENV_PY"
		if [[ -z "$RUN_ID" ]]; then
			RUN_ID="run-$(date +%Y%m%d-%H%M%S)-$$"
		fi
		if [[ -z "$PORT" ]]; then
			PORT="$(pick_free_port)"
		fi

		RUN_DIR="/tmp/pixoo-verify-run-$RUN_ID"
		EVIDENCE_DIR="/tmp/pixoo-verify-evidence/$RUN_ID"
		mkdir -p "$RUN_DIR" "$EVIDENCE_DIR"

		LOG_FILE="$EVIDENCE_DIR/server.log"
		PID_FILE="$RUN_DIR/server.pid"
		ENV_FILE="$RUN_DIR/env.sh"

		if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
			die "Instance for run-id '$RUN_ID' is already running (PID $(cat "$PID_FILE"))"
		fi

		if [[ "$NO_API_KEY" == "true" ]]; then
			API_KEY=""
		fi

		# Spawn uvicorn detached in a new session so it survives across shell invocations.
		SERVER_PID="$(
			cd "$REPO_ROOT"
			PIXOO_SIMULATED=true \
			PIXOO_IP=127.0.0.1 \
			API_KEY="$API_KEY" \
			LOG_LEVEL=INFO \
			MANUAL_MODE_TIMEOUT="$MANUAL_TIMEOUT" \
			APP_INACTIVITY_TIMEOUT="$INACTIVITY_TIMEOUT" \
			"$VENV_PY" -c '
import os, subprocess, sys
port, log_file = sys.argv[1], sys.argv[2]
with open(log_file, "wb") as lf:
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "src.main:app", "--host", "127.0.0.1", "--port", port],
        stdin=subprocess.DEVNULL,
        stdout=lf,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        close_fds=True,
    )
print(proc.pid)
' "$PORT" "$LOG_FILE"
		)"
		echo "$SERVER_PID" >"$PID_FILE"
		cat >"$ENV_FILE" <<EOF
export RUN_ID="$RUN_ID"
export PORT="$PORT"
export BASE_URL="http://127.0.0.1:$PORT"
export API_URL="http://127.0.0.1:$PORT/api/v1"
export API_KEY="$API_KEY"
export NO_API_KEY="$NO_API_KEY"
export SERVER_PID="$SERVER_PID"
export RUN_DIR="$RUN_DIR"
export EVIDENCE_DIR="$EVIDENCE_DIR"
export LOG_FILE="$LOG_FILE"
EOF

		# Wait for /health, /api/v1/status (simulated: true), and worker loop startup log.
		READY="false"
		for _ in $(seq 1 50); do
			if ! kill -0 "$SERVER_PID" 2>/dev/null; then
				echo "Server exited prematurely. Log:" >&2
				cat "$LOG_FILE" >&2
				exit 1
			fi
			if curl -sf "http://127.0.0.1:$PORT/health" >/dev/null 2>&1 \
				&& curl -sf "http://127.0.0.1:$PORT/api/v1/status" | grep -q '"simulated":true' \
				&& grep -q "Worker loop started in SIMULATED mode" "$LOG_FILE" 2>/dev/null; then
				READY="true"
				break
			fi
			sleep 0.2
		done

		if [[ "$READY" != "true" ]]; then
			kill "$SERVER_PID" 2>/dev/null || true
			echo "Timed out waiting for server readiness. Log:" >&2
			cat "$LOG_FILE" >&2
			exit 1
		fi

		echo "RUN_ID=$RUN_ID"
		echo "PORT=$PORT"
		echo "API_URL=http://127.0.0.1:$PORT/api/v1"
		echo "SERVER_PID=$SERVER_PID"
		echo "EVIDENCE_DIR=$EVIDENCE_DIR"
		echo "ENV_FILE=$ENV_FILE"
		;;

	doctor)
		[[ -n "$RUN_ID" ]] || die "doctor requires --run-id ID"
		ENV_FILE="/tmp/pixoo-verify-run-$RUN_ID/env.sh"
		[[ -f "$ENV_FILE" ]] || die "No active run metadata at $ENV_FILE"
		# shellcheck disable=SC1090
		source "$ENV_FILE"

		# 1. Process alive
		kill -0 "$SERVER_PID" 2>/dev/null || die "Process $SERVER_PID is not running"

		# 2. Port owned by our PID (when lsof is available)
		if command -v lsof >/dev/null 2>&1; then
			PORT_PIDS="$(lsof -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null || true)"
			echo "$PORT_PIDS" | grep -qx "$SERVER_PID" \
				|| die "Port $PORT is not owned by PID $SERVER_PID (found: ${PORT_PIDS:-none})"
		fi

		# 3. /health returns 200 ok
		HEALTH="$(curl -sf "$BASE_URL/health")" || die "GET $BASE_URL/health failed"
		echo "$HEALTH" | grep -q '"status":"ok"' || die "Unexpected /health payload: $HEALTH"

		# 4. /api/v1/status returns running + simulated: true
		STATUS="$(curl -sf "$API_URL/status")" || die "GET $API_URL/status failed"
		echo "$STATUS" | grep -q '"status":"running"' || die "Unexpected /status payload: $STATUS"
		echo "$STATUS" | grep -q '"simulated":true' || die "Instance is NOT in simulated mode: $STATUS"

		# 5. Worker loop confirmed started in simulated mode
		grep -q "Worker loop started in SIMULATED mode" "$LOG_FILE" \
			|| die "Worker loop startup line missing from $LOG_FILE"

		# 6. Read-only auth check: sending an invalid mode probes verify_api_key without mutating state.
		if [[ "$NO_API_KEY" == "true" ]]; then
			AUTH_CODE="$(curl -s -o /dev/null -w '%{http_code}' -X POST "$API_URL/mode/set?mode=__doctor_probe__")"
			[[ "$AUTH_CODE" == "403" ]] || die "Expected 403 fail-closed without API_KEY, got $AUTH_CODE"
			AUTH_STATE="fail-closed (403, no API_KEY configured)"
		else
			AUTH_CODE="$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "X-API-Key: $API_KEY" "$API_URL/mode/set?mode=__doctor_probe__")"
			[[ "$AUTH_CODE" == "400" ]] || die "Auth check failed: expected 400 for invalid mode with valid key, got $AUTH_CODE"
			AUTH_STATE="valid (X-API-Key accepted)"
		fi

		echo "DOCTOR OK"
		echo "  run_id:   $RUN_ID"
		echo "  pid:      $SERVER_PID (owns port $PORT)"
		echo "  url:      $API_URL"
		echo "  auth:     $AUTH_STATE"
		echo "  status:   $STATUS"
		echo "  evidence: $EVIDENCE_DIR"
		;;

	stop)
		[[ -n "$RUN_ID" ]] || die "stop requires --run-id ID"
		RUN_DIR="/tmp/pixoo-verify-run-$RUN_ID"
		PID_FILE="$RUN_DIR/server.pid"
		ENV_FILE="$RUN_DIR/env.sh"

		if [[ -f "$PID_FILE" ]]; then
			SERVER_PID="$(cat "$PID_FILE")"
			if kill -0 "$SERVER_PID" 2>/dev/null; then
				kill -TERM "$SERVER_PID" 2>/dev/null || true
				for _ in $(seq 1 25); do
					kill -0 "$SERVER_PID" 2>/dev/null || break
					sleep 0.2
				done
				if kill -0 "$SERVER_PID" 2>/dev/null; then
					kill -KILL "$SERVER_PID" 2>/dev/null || true
				fi
			fi
		fi

		EVIDENCE_DIR="/tmp/pixoo-verify-evidence/$RUN_ID"
		if [[ -f "$ENV_FILE" ]]; then
			# shellcheck disable=SC1090
			source "$ENV_FILE"
		fi

		rm -rf "$RUN_DIR"
		echo "STOPPED run_id=$RUN_ID (scratch removed; evidence preserved at $EVIDENCE_DIR)"
		;;

	*)
		die "Usage: $0 {launch|doctor|stop} [--run-id ID] [--port PORT] [--api-key KEY] [--no-api-key] [--manual-timeout SEC] [--inactivity-timeout SEC]"
		;;
esac
