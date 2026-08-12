#!/usr/bin/env bash
set -euo pipefail
cd /app

mkdir -p data logs

case "${1:-ui}" in
  ui)
    exec streamlit run ui/app.py \
      --server.address=0.0.0.0 \
      --server.port=8501 \
      --browser.gatherUsageStats=false
    ;;
  scan-alert)
    exec python main.py scan-alert
    ;;
  analyze)
    shift || true
    exec python main.py analyze "$@"
    ;;
  bash|sh)
    exec /bin/bash
    ;;
  *)
    exec "$@"
    ;;
esac
