#!/usr/bin/env bash
set +x +v
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

# 由工作台先读取项目 .env，再使用同一套密钥路径与文件解析规则。
export O2_KEYPOOL_ENABLED=1
o2_port="${O2_PORT:-8502}"
exec "${PYTHON_CMD:-python3}" -m streamlit run audit_product/app.py --server.headless true --server.address 127.0.0.1 --server.port "$o2_port" "$@"
