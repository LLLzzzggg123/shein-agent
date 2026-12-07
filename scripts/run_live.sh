#!/usr/bin/env bash
set +x +v
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

o2_key_file=~/.o2_keypool.env
if [[ ! -f "$o2_key_file" ]]; then
    o2_key_file=~/.o2_live.env
fi
if [[ ! -f "$o2_key_file" ]]; then
    printf '%s\n' '未检测到密钥文件，将以演示模式启动'
    exec ./scripts/run_demo.sh "$@"
fi

unset OPENAI_API_KEY
set -a
if ! source "$o2_key_file" >/dev/null 2>&1; then
    printf '%s\n' '密钥文件无法加载，将以演示模式启动。请到「怎么用 / 名词解释」查看恢复步骤。'
    exec ./scripts/run_demo.sh "$@"
fi
set +a
export O2_KEYPOOL_ENABLED=1
exec python -m streamlit run audit_product/app.py --server.headless true --server.address 127.0.0.1 --server.port 8502 "$@"
