#!/usr/bin/env bash
# =============================================================================
# O2 商品审核官 - 依赖锁定安装脚本
# =============================================================================
# 用途: 复现安装 audit_product/requirements.lock 中锁定的依赖版本
# 环境要求: Python 3.12+ (推荐 3.13), 支持 conda / venv / 系统 Python
# 生成日期: 2026-12-07
#
# 使用方法:
#   ./scripts/install_locked.sh
#
# 中国网络提示: 安装前可先设置代理:
#   export https_proxy=http://your-proxy:port
#   export http_proxy=http://your-proxy:port
#
# 注意: 此脚本只安装依赖，不修改现有环境配置。
# =============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
LOCK_FILE="$PROJECT_ROOT/audit_product/requirements.lock"

echo "=== O2 商品审核官 - 依赖锁定安装 ==="
echo ""

# 检查锁定文件
if [[ ! -f "$LOCK_FILE" ]]; then
    echo "错误: 锁定文件不存在: $LOCK_FILE"
    echo "请确认 audit_product/requirements.lock 已生成"
    exit 1
fi

echo "锁定文件: $LOCK_FILE"
echo ""

# 自动检测 Python 环境
detect_python_env() {
    if [[ -n "${VIRTUAL_ENV:-}" ]]; then
        echo "venv"
        echo "虚拟环境: $VIRTUAL_ENV"
    elif [[ -n "${CONDA_DEFAULT_ENV:-}" ]]; then
        echo "conda"
        echo "Conda 环境: $CONDA_DEFAULT_ENV"
    elif command -v conda &> /dev/null; then
        echo "conda-available"
        echo "Conda 可用但未激活，使用当前 Python"
    else
        echo "system"
        echo "使用系统 Python"
    fi
}

# 检查 Python 版本
PYTHON_CMD="${PYTHON_CMD:-python3}"
PYTHON_VERSION=$("$PYTHON_CMD" -c 'import platform; print(platform.python_version())')
echo "Python 版本: $PYTHON_VERSION"
echo "Python 路径: $(command -v "$PYTHON_CMD" 2>/dev/null || echo '未找到')"

ENV_TYPE=$(detect_python_env | head -1)
detect_python_env | tail -1

if [[ ! "$PYTHON_VERSION" =~ ^3\.1[23]\. ]]; then
    echo "提示: 锁定文件基于 Python 3.13 生成，当前版本可能不完全兼容"
fi
echo ""

# 安装依赖
echo "开始安装锁定依赖..."
echo ""

# 使用 pip 安装
"$PYTHON_CMD" -m pip install -r "$LOCK_FILE" --quiet

echo ""
echo "=== 安装完成 ==="
echo ""

# 验证关键依赖
echo "验证关键依赖版本:"
echo ""

verify_package() {
    local pkg=$1
    local expected=$2
    local actual=$("$PYTHON_CMD" -m pip show "$pkg" 2>/dev/null | grep "^Version:" | awk '{print $2}' || echo "未安装")
    if [[ "$actual" == "$expected" ]]; then
        echo "  ✓ $pkg: $actual"
    else
        echo "  ✗ $pkg: $actual (期望: $expected)"
    fi
}

verify_package "streamlit" "1.68.0"
verify_package "Pillow" "11.1.0"
verify_package "streamlit-shadcn-ui" "1.6.0"

echo ""
echo "=== 验证完成 ==="
echo ""

# 根据环境类型给出启动建议
if [[ "$ENV_TYPE" == "conda" ]]; then
    echo "后续步骤:"
    echo "  1. 启动工作台: ./scripts/run_demo.sh    (演示模式)"
    echo "                   ./scripts/run_live.sh    (实时模式，需密钥)"
    echo "  2. 运行自检: python scripts/verify_live.py"
elif [[ "$ENV_TYPE" == "venv" ]]; then
    echo "后续步骤:"
    echo "  1. 确保虚拟环境已激活: source $VIRTUAL_ENV/bin/activate"
    echo "  2. 启动工作台: ./scripts/run_demo.sh    (演示模式)"
    echo "                   ./scripts/run_live.sh    (实时模式，需密钥)"
    echo "  3. 运行自检: python scripts/verify_live.py"
else
    echo "后续步骤:"
    echo "  1. 启动工作台: ./scripts/run_demo.sh    (演示模式)"
    echo "                   ./scripts/run_live.sh    (实时模式，需密钥)"
    echo "  2. 运行自检: $PYTHON_CMD scripts/verify_live.py"
fi
echo ""
