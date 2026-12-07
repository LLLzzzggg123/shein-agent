#!/usr/bin/env bash
set +x +v
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

export OPENAI_API_KEY=
exec python -m streamlit run audit_product/app.py --server.headless true --server.address 127.0.0.1 --server.port 8502 "$@"
