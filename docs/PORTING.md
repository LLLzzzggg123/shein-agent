# 全新环境部署指南

本文档说明如何在全新机器上从零搭建 O2 商品审核官工作台。

## 目录

1. [环境要求](#环境要求)
2. [快速开始](#快速开始)
3. [手动安装步骤](#手动安装步骤)
4. [密钥配置](#密钥配置)
5. [启动工作台](#启动工作台)
6. [验证部署](#验证部署)
7. [可选组件](#可选组件)
8. [常见报错对照](#常见报错对照)
9. [环境变量参考](#环境变量参考)

---

## 环境要求

| 项目 | 要求 |
|------|------|
| Python | 3.12 或 3.13（推荐 3.13） |
| 操作系统 | Linux x86_64 已验证。macOS 可按同一流程安装，尚待实机复测 |
| 磁盘 | ≥ 2 GB（不含模型权重） |
| 网络 | 可访问 pip 软件源。实时审核还需访问模型端点 |

**不需要**：GPU、vLLM、Playwright、conda（venv 即可）。

---

## 快速开始

```bash
# 1. 进入已检出的项目
cd /path/to/shein-agent
export O2_PACK="/path/to/O2_AI商品审核官_资料包"

# 2. 运行引导脚本（自动检测环境）
./scripts/bootstrap_fresh.sh

# 或创建 conda 环境后激活
./scripts/bootstrap_fresh.sh --conda
# conda activate o2

# 或指定创建 venv 所用的 Python
./scripts/bootstrap_fresh.sh --venv /usr/bin/python3.13

# 3. 按脚本输出激活环境，例如默认 venv
source .venv/bin/activate
./scripts/run_demo.sh

# 4. 浏览器访问
# http://127.0.0.1:8502
```

将 `O2_PACK` 指向含 `01_规则包/` 至 `04_最小对接样例/` 的资料包目录。若官方目录已经放在仓库根目录或其下的 `O2_AI商品审核官_资料包/`，也可使用自动定位。

---

## 手动安装步骤

### 1. 创建虚拟环境

**方式 A：venv**

```bash
python3.13 -m venv .venv
source .venv/bin/activate
```

**方式 B：conda**

```bash
conda create -n o2 python=3.13 -y
conda activate o2
```

### 2. 安装依赖

```bash
pip install --upgrade pip

# 中国网络提示：先设置代理
# export https_proxy=http://your-proxy:port
# export http_proxy=http://your-proxy:port

pip install -r audit_product/requirements.lock
```

### 3. 确认安装

```bash
python -m audit_product --help
```

---

## 密钥配置

工作台有两种运行模式：

| 模式 | 说明 | 密钥需求 |
|------|------|----------|
| 演示模式 | 使用预置回放数据 | 无 |
| 实时模式 | 调用千问 API 审核 | 需要 |

### 演示模式

无需密钥，直接启动：

```bash
./scripts/run_demo.sh
```

### 实时模式

密钥文件填写普通键值行。网关地址、密钥文件路径和资料包位置可放在项目的 `.env`。启动端口通过终端中的 `O2_PORT` 或命令行参数设置。

**单密钥**：

```bash
# 创建仅当前用户可读写的文件，再用编辑器填写 OPENAI_API_KEY
(umask 077 && touch ~/.o2_live.env)
chmod 600 ~/.o2_live.env
```

**多密钥池**（提高并发）：

```bash
# 创建文件，再用编辑器填写 OPENAI_API_KEY_1、OPENAI_API_KEY_2 等
(umask 077 && touch ~/.o2_keypool.env)
chmod 600 ~/.o2_keypool.env
```

路径可用环境变量覆盖，带空格的路径放在引号内。

```bash
export O2_KEYPOOL_FILE="/path/to/private config/keypool.env"
export O2_LIVE_ENV="/path/to/private config/live.env"
```

---

## 启动工作台

```bash
# 演示模式
./scripts/run_demo.sh

# 实时模式（自动检测密钥）
./scripts/run_live.sh

# 自定义端口
O2_PORT=8503 ./scripts/run_demo.sh

# 或传 Streamlit 参数
./scripts/run_demo.sh --server.port 8503
```

浏览器访问 `http://127.0.0.1:8502`（或自定义端口）。

---

## 验证部署

### 冒烟测试

```bash
# CLI 入口
python -m audit_product --help

# 运行测试
python -m unittest discover -s tests
python -m unittest discover -s audit_product/tests
```

### 连通自检（实时模式）

```bash
O2_KEYPOOL_ENABLED=1 python scripts/verify_live.py

# 逐槽位检查
python scripts/verify_live.py --pool-check
```

### 演示启动验证

```bash
./scripts/run_demo.sh &
sleep 3
curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8502/
# 期望输出: 200
```

---

## 可选组件

### Playwright / Chromium

仅在自动化 UI 验收时需要。日常使用不需要。

```bash
pip install playwright
playwright install chromium
```

### GPU / vLLM 本地推理

项目默认调用千问远程 API。如需另行部署本地推理服务，可采用以下步骤。

1. 下载 Qwen3.8-27B 到项目根目录的 `Qwen3.8-27B/`
2. 安装 vLLM 并启动本地推理服务
3. 将 `OPENAI_BASE_URL` 指向兼容接口，将 `O2_AUDIT_MODEL` 设为服务发布的模型 ID

**注意**：当前代码不包含本地模型加载逻辑，需自行扩展。

### 代理设置

中国网络环境下，安装依赖和调用 API 可能需要代理：

```bash
export https_proxy=http://your-proxy:port
export http_proxy=http://your-proxy:port
export HTTPS_PROXY=http://your-proxy:port
export HTTP_PROXY=http://your-proxy:port
```

---

## 常见报错对照

| 报错 | 原因 | 解决 |
|------|------|------|
| `ModuleNotFoundError: No module named 'streamlit'` | 依赖未安装 | `pip install -r audit_product/requirements.lock` |
| 工作台显示演示模式 | 密钥缺失或当前密钥路径不可读 | 检查 `O2_LIVE_ENV` 或 `O2_KEYPOOL_FILE` |
| `密钥文件无法加载` | 文件权限或格式错误 | `chmod 600 ~/.o2_live.env`，检查格式 |
| `Address already in use` | 端口 8502 被占用 | `O2_PORT=8503 ./scripts/run_demo.sh` |
| `Python 版本不兼容` | Python < 3.12 | 安装 Python 3.12 或 3.13 |
| `conda run: command not found` | 未使用 conda | 直接用 `python` 而非 `conda run` |

---

## 环境变量参考

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `O2_PORT` | `8502` | Streamlit 监听端口 |
| `O2_KEYPOOL_FILE` | `~/.o2_keypool.env` | 多密钥池文件路径 |
| `O2_LIVE_ENV` | `~/.o2_live.env` | 单密钥文件路径 |
| `O2_PRODUCT_DB` | `var/product/product.sqlite` | 状态数据库路径 |
| `O2_PACK` | （自动推导） | 资料包根目录 |
| `O2_PROTOCOL_DIR` | （自动推导） | 官方协议工具目录 |
| `O2_AUDIT_MODEL` | `qwen3.7-flash` | 审核模型 |
| `O2_OCR_MODEL` | `qwen3.5-ocr` | OCR 模型 |
| `O2_ANNOTATE_MODEL` | `qwen-vl-ocr` | 标注模型 |
| `O2_KEY_CONCURRENCY` | `4` | 单密钥最大并发请求 |
| `O2_KEY_QUEUE_TIMEOUT` | `65` | 密钥排队超时（秒） |
| `PYTHON_CMD` | `python3` | 启动或安装用的 Python，可传绝对路径 |
| `VENV_DIR` | 仓库内 `.venv/` | 引导脚本的虚拟环境目录 |
| `O2_CONDA_ENV` | `o2` | `--conda` 选择的环境名 |

---

## 项目结构

```
O2_AI商品审核官_资料包/
├── audit_agent/          # Agent 核心逻辑
├── audit_product/        # 工作台（Streamlit）
├── scripts/              # 启动和辅助脚本
│   ├── run_demo.sh       # 演示模式启动
│   ├── run_live.sh       # 实时模式启动
│   ├── bootstrap_fresh.sh # 全新环境引导
│   └── verify_live.py    # 连通自检
├── tests/                # Agent 测试
├── docs/                 # 文档
├── var/                  # 运行时数据（自动生成）
├── 01_规则包/            # 官方规则数据
├── 02_协议与评分/        # 官方协议工具
├── 03_公开开发集/        # 公开测试数据
└── 04_最小对接样例/      # 最小示例
```
