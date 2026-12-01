#!/usr/bin/env bash
cd "$(dirname "$0")"
export PYTHONIOENCODING=utf-8
export PYTHONUTF8=1
if command -v python3 >/dev/null 2>&1; then
  exec python3 scripts/start_app.py "$@"
fi
echo "python3 를 찾지 못했습니다. Python 3.10 이상을 설치하세요."
exit 1
