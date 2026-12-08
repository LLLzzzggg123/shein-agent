#!/usr/bin/env bash
# 为工作台准备独立 Python 环境并安装锁定依赖。
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

usage() {
    printf '%s\n' '用法: ./scripts/bootstrap_fresh.sh [--conda | --venv [Python 路径]]'
}

detect_python() {
    for candidate in python3.13 python3.12 python3; do
        if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c "$version_check"; then
            printf '%s\n' "$candidate"
            return
        fi
    done
    return 1
}

version_check='import sys; sys.exit(sys.version_info[:2] not in {(3, 12), (3, 13)})'
venv_dir="${VENV_DIR:-$PWD/.venv}"
mode="${1:-auto}"
case "$mode" in
    --help|-h)
        usage
        exit 0
        ;;
    --conda)
        if [[ $# -ne 1 ]] || ! command -v conda >/dev/null 2>&1; then
            printf '%s\n' '请安装 conda 并直接使用 --conda，或用 --venv 创建虚拟环境。' >&2
            exit 1
        fi
        conda_env="${O2_CONDA_ENV:-o2}"
        if ! conda run -n "$conda_env" bash -c true >/dev/null 2>&1; then
            conda create -n "$conda_env" python=3.13 -y
        fi
        python_cmd=(conda run --no-capture-output -n "$conda_env" python)
        activation=$(printf 'conda activate %q' "$conda_env")
        ;;
    auto|--venv)
        if [[ $# -gt 2 ]]; then
            usage >&2
            exit 1
        fi
        if [[ "$mode" == auto && -n "${VIRTUAL_ENV:-}${CONDA_DEFAULT_ENV:-}" ]] &&
            python3 -c "$version_check"; then
            python_cmd=(python3)
            activation=
        else
            interpreter="${2:-}"
            if [[ -z "$interpreter" ]]; then
                interpreter=$(detect_python) || {
                    printf '%s\n' '未找到 Python 3.12 或 3.13。' >&2
                    exit 1
                }
            fi
            "$interpreter" -c "$version_check" || {
                printf '%s\n' '请为 --venv 指定 Python 3.12 或 3.13。' >&2
                exit 1
            }
            if [[ ! -x "$venv_dir/bin/python" ]]; then
                "$interpreter" -m venv "$venv_dir"
            fi
            python_cmd=("$venv_dir/bin/python")
            activation=$(printf 'source %q' "$venv_dir/bin/activate")
        fi
        ;;
    *)
        usage >&2
        exit 1
        ;;
esac

"${python_cmd[@]}" -c "$version_check" || {
    printf '%s\n' '所选环境需要 Python 3.12 或 3.13。' >&2
    exit 1
}
"${python_cmd[@]}" -m pip install -r audit_product/requirements.lock
"${python_cmd[@]}" -m audit_product --help >/dev/null
printf '%s\n' '安装完成，工作台 CLI 可用。'
if [[ -n "$activation" ]]; then
    printf '请在当前终端执行 %s\n' "$activation"
fi
printf '%s\n' '将 O2_PACK 指向官方资料包后，运行 ./scripts/run_demo.sh 或 ./scripts/run_live.sh。'
printf '浏览器访问 http://127.0.0.1:%s\n' "${O2_PORT:-8502}"
