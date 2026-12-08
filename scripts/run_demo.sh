#!/usr/bin/env bash
set +x +v
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

export OPENAI_API_KEY=
o2_port="${O2_PORT:-8502}"
exec "${PYTHON_CMD:-python3}" -m streamlit run audit_product/app.py --server.headless true --server.address 127.0.0.1 --server.port "$o2_port" "$@"
