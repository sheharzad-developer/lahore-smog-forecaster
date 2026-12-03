#!/usr/bin/env bash
# Start the Lahore Smog Forecaster locally: checks, then backend + frontend.
#
#   ./scripts/dev.sh
#
# Backend:  http://127.0.0.1:8000  (API docs at /docs)
# Frontend: http://localhost:5173
# Press Ctrl+C to stop both. Other ports: BACKEND_PORT=8001 FRONTEND_PORT=5174 ./scripts/dev.sh

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="$ROOT/backend/.venv/bin/python"
OLLAMA_URL="${OLLAMA_URL:-http://127.0.0.1:11434}"
BACKEND_PORT="${BACKEND_PORT:-8000}"
FRONTEND_PORT="${FRONTEND_PORT:-5173}"

ok()   { printf '  \033[32m✓\033[0m %s\n' "$1"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$1"; }
fail() { printf '  \033[31m✗\033[0m %s\n' "$1"; exit 1; }

echo "Checking the local setup..."

[[ -x "$PYTHON" ]] || fail "backend/.venv not found. Create it: python3 -m venv backend/.venv && backend/.venv/bin/pip install -r backend/requirements-dev.txt"
ok "Python environment"

[[ -f "$ROOT/backend/.env" ]] || fail "backend/.env not found. Copy backend/.env.example to backend/.env and fill in your values."
ok "backend/.env present"

[[ -d "$ROOT/frontend/node_modules" ]] || fail "Frontend dependencies missing. Run: (cd frontend && npm install)"
ok "Frontend dependencies"

if (cd "$ROOT/backend" && "$PYTHON" -c "from database import get_db_connection; get_db_connection().close()" 2>/dev/null); then
  ok "PostgreSQL reachable"
else
  fail "Can't connect to PostgreSQL. Start it (e.g. brew services start postgresql@17) and check DATABASE_URL in backend/.env."
fi

if [[ -f "$ROOT/ml/models/learning_alliance_v2_24h.pkl" ]]; then
  ok "24-hour model file present"
else
  warn "24-hour model file missing: the forecast will return 503. Download it: $PYTHON backend/fetch_models.py"
fi

if curl -fsS "$OLLAMA_URL/api/version" >/dev/null 2>&1; then
  ok "Ollama running (the assistant will use the local model)"
else
  warn "Ollama not running: the assistant will answer directly from the data. Start it with: ollama serve"
fi

for port in "$BACKEND_PORT" "$FRONTEND_PORT"; do
  if lsof -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
    fail "Port $port is already in use (an older server still running?). Stop it first: lsof -iTCP:$port -sTCP:LISTEN"
  fi
done

echo
echo "Starting backend on http://127.0.0.1:$BACKEND_PORT and frontend on http://localhost:$FRONTEND_PORT ..."

# Stop a process and everything it started (npm starts vite; uvicorn --reload starts a worker)
kill_tree() {
  local child
  for child in $(pgrep -P "$1" 2>/dev/null); do
    kill_tree "$child"
  done
  kill "$1" 2>/dev/null || true
}

cleanup() {
  trap - EXIT INT TERM
  echo
  echo "Stopping..."
  [[ -n "${BACKEND_PID:-}" ]] && kill_tree "$BACKEND_PID"
  [[ -n "${FRONTEND_PID:-}" ]] && kill_tree "$FRONTEND_PID"
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

(cd "$ROOT/backend" && ALLOWED_ORIGINS="${ALLOWED_ORIGINS:-http://localhost:$FRONTEND_PORT,http://127.0.0.1:$FRONTEND_PORT}" \
  exec "$PYTHON" -m uvicorn main:app --host 127.0.0.1 --port "$BACKEND_PORT" --reload) &
BACKEND_PID=$!

# The environment variable takes priority over frontend/.env, so the ports always match
(cd "$ROOT/frontend" && VITE_API_BASE_URL="http://127.0.0.1:$BACKEND_PORT" \
  exec npm run dev -- --host localhost --port "$FRONTEND_PORT" --strictPort) &
FRONTEND_PID=$!

# Stop both if either exits (a loop, because macOS bash 3.2 has no "wait -n")
while kill -0 "$BACKEND_PID" 2>/dev/null && kill -0 "$FRONTEND_PID" 2>/dev/null; do
  sleep 1
done
