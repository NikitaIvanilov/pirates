#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="${PYTHON:-python3}"
VENV_DIR="${PIRATES_VENV:-$ROOT_DIR/.venv}"
HOST="${PIRATES_HOST:-127.0.0.1}"
CLIENT_HOST="${PIRATES_CLIENT_HOST:-127.0.0.1}"
PORT="${PIRATES_PORT:-7777}"

die() {
    printf 'Ошибка: %s\n' "$*" >&2
    exit 1
}

command -v "$PYTHON_BIN" >/dev/null 2>&1 || die "Не найден $PYTHON_BIN."
"$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' \
    || die "Нужен Python 3.12+. Можно указать: PYTHON=python3.12 ./run.sh"

[[ "$PORT" =~ ^[0-9]+$ ]] && (( PORT >= 1 && PORT <= 65535 )) \
    || die "PIRATES_PORT должен быть числом от 1 до 65535."

[[ -x "$VENV_DIR/bin/python" ]] || {
    printf 'Создаю виртуальное окружение: %s\n' "$VENV_DIR"
    "$PYTHON_BIN" -m venv "$VENV_DIR"
}
VENV_PY="$VENV_DIR/bin/python"

"$VENV_PY" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' \
    || die "В выбранном виртуальном окружении неподходящая версия Python."

STATE_HOME="${XDG_STATE_HOME:-${HOME:?Переменная HOME не задана}/.local/state}"
STATE_DIR="$STATE_HOME/pirates"
SERVER_LOG="$STATE_DIR/server.log"
mkdir -p "$STATE_DIR"

PROJECT_HASH="$(sha256sum "$ROOT_DIR/pyproject.toml" | cut -d ' ' -f 1)"
INSTALL_MARKER="$VENV_DIR/.pirates-dependencies.sha256"
if [[ ! -f "$INSTALL_MARKER" ]] \
    || [[ "$(cat "$INSTALL_MARKER")" != "$PROJECT_HASH" ]] \
    || ! "$VENV_PY" -c 'import pygame; import engine.server' >/dev/null 2>&1; then
    printf 'Устанавливаю Pirates, Pygame и Everwild Engine...\n'
    "$VENV_PY" -m pip install --upgrade pip
    "$VENV_PY" -m pip install -e "$ROOT_DIR"
    printf '%s\n' "$PROJECT_HASH" > "$INSTALL_MARKER"
fi

SERVER_PID=""
cleanup() {
    local status=$?
    trap - EXIT INT TERM
    if [[ -n "$SERVER_PID" ]] && kill -0 "$SERVER_PID" 2>/dev/null; then
        printf '\nОстанавливаю сервер Pirates...\n'
        kill -TERM "$SERVER_PID" 2>/dev/null || true
        wait "$SERVER_PID" 2>/dev/null || true
    fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

: > "$SERVER_LOG"
printf 'Запускаю сервер на %s:%s...\n' "$HOST" "$PORT"
"$VENV_PY" -u "$ROOT_DIR/server_main.py" --host "$HOST" --port "$PORT" \
    >"$SERVER_LOG" 2>&1 &
SERVER_PID=$!

READY=0
for (( attempt = 0; attempt < 100; attempt++ )); do
    if grep -Fq "listening on $HOST:$PORT" "$SERVER_LOG"; then
        READY=1
        break
    fi
    if ! kill -0 "$SERVER_PID" 2>/dev/null; then
        break
    fi
    sleep 0.1
done

if (( READY == 0 )); then
    printf 'Не удалось запустить сервер. Журнал:\n' >&2
    tail -n 40 "$SERVER_LOG" >&2 || true
    exit 1
fi

printf 'Сервер готов. Журнал: %s\n' "$SERVER_LOG"
printf 'Запускаю клиент Pirates...\n'

set +e
"$VENV_PY" "$ROOT_DIR/client_main.py" "$CLIENT_HOST" "$PORT" "$@"
CLIENT_STATUS=$?
set -e

if (( CLIENT_STATUS != 0 )); then
    printf '\nКлиент завершился с ошибкой. Журнал сервера:\n' >&2
    tail -n 30 "$SERVER_LOG" >&2 || true
fi
exit "$CLIENT_STATUS"
