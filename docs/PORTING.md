# 全新环境部署与运行指南

本文说明如何在全新机器上从零搭建并运行 O2 商品审核官工作台，含密钥配置、自检和故障排查。面向部署者和现场演示人员；连通自检需要有效的实时密钥。Agent CLI 的用法见 [audit_agent/README.md](../audit_agent/README.md)。

## 目录

1. [环境要求](#环境要求)
2. [快速开始](#快速开始)
3. [手动安装](#手动安装)
4. [密钥配置](#密钥配置)
5. [启动工作台](#启动工作台)
6. [验证与自检](#验证与自检)
7. [故障排查](#故障排查)
8. [可选组件](#可选组件)
9. [环境变量参考](#环境变量参考)
10. [附录：移植性审计](#附录移植性审计)

---

## 环境要求

| 项目 | 要求 |
|------|------|
| Python | 3.12 或 3.13（推荐 3.13；实测 3.13.5） |
| 操作系统 | Linux x86_64 已验证。macOS 可按同一流程安装，尚待实机复测 |
| 内存 / 磁盘 | ≥ 8 GB / ≥ 2 GB（不含模型权重） |
| 网络 | 可访问 pip 软件源。实时审核还需访问千问网关 |

**不需要**：GPU、vLLM、Playwright、conda（venv 即可）。

---

## 快速开始

```bash
# 1. 进入已检出的项目
cd /path/to/shein-agent
export O2_PACK="/path/to/O2_AI商品审核官_资料包"

# 2. 建立仓库内的虚拟环境并安装锁定依赖
./scripts/bootstrap_fresh.sh --venv
# 或指定创建 venv 所用的 Python
./scripts/bootstrap_fresh.sh --venv /usr/bin/python3.13

# 3. 激活新环境，启动演示
source .venv/bin/activate
./scripts/run_demo.sh

# 4. 浏览器访问
# http://127.0.0.1:8502
```

使用 conda 时，可运行 `./scripts/bootstrap_fresh.sh --conda` 并按脚本提示激活。

`O2_PACK` 指向含 `01_规则包/` 至 `04_最小对接样例/` 的资料包目录。若官方目录已在仓库根目录或其下的 `O2_AI商品审核官_资料包/`，也可使用自动定位。

---

## 手动安装

```bash
# venv（或 conda create -n o2 python=3.13 && conda activate o2）
python3.13 -m venv .venv
source .venv/bin/activate

pip install --upgrade pip
# 中国网络先设代理：export https_proxy=http://your-proxy:port
pip install -r audit_product/requirements.lock

# 确认安装
python -m audit_product --help
```

复现锁定安装也可直接 `./scripts/install_locked.sh`。基于当前环境重新生成锁文件：

```bash
pip freeze > audit_product/requirements.lock
```

---

## 密钥配置

演示模式使用 [仓库内的演示回放](../audit_product/demo_data/)，无需密钥。实时模式调用千问 API，需要密钥。项目级配置可从 [.env.example](../.env.example) 起步。密钥文件填写普通键值行，路径可用 `O2_LIVE_ENV` / `O2_KEYPOOL_FILE` 覆盖，带空格的路径放引号内。

**单密钥**（在服务器终端执行，按提示粘贴，输入不显示；以 `600` 权限保存 `~/.o2_live.env`）：

```bash
(
  set +x +v
  umask 077
  read -rsp '粘贴你的千问密钥，输入不会显示：' o2_key && printf '\n' &&
    touch ~/.o2_live.env && chmod 600 ~/.o2_live.env &&
    printf 'OPENAI_API_KEY=%q\n' "$o2_key" > ~/.o2_live.env
)
```

**多密钥池**（提高并发）：编辑 `~/.o2_keypool.env`（权限 `600`），按 `OPENAI_API_KEY_2=<密钥>` 格式填槽，1–6 号槽预留，用完可新增。

---

## 启动工作台

```bash
./scripts/run_demo.sh          # 演示模式（无需密钥）
./scripts/run_live.sh          # 实时模式（优先密钥池，缺池用单密钥，都缺则演示模式）
O2_PORT=8503 ./scripts/run_demo.sh          # 自定义端口
./scripts/run_demo.sh --server.port 8503    # 或传 Streamlit 参数
```

浏览器访问 `http://127.0.0.1:8502`（或自定义端口）。Streamlit 直启等价命令：

```bash
streamlit run audit_product/app.py \
  --server.headless true --server.address 127.0.0.1 --server.port 8502
```

状态库默认 `var/product/product.sqlite`，可用 `O2_PRODUCT_DB` 指向独立验收库；输入快照、产物、报告和导出文件保存在数据库旁，重启沿用同一数据库及所在目录。

---

## 验证与自检

```bash
# 冒烟测试
python -m audit_product --help
python -m unittest discover -s tests
python -m unittest discover -s audit_product/tests

# 演示启动验证
./scripts/run_demo.sh &
sleep 3
curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8502/
# 期望输出: 200
```

**连通自检（实时模式）**：浏览器打开工作台 → 侧栏「怎么用 / 名词解释」→「运行连通自检」，确认审核模型、密钥掩码、单次往返耗时。命令行端到端验证使用终端环境变量。若在工作台 `.env` 中指定了自定义密钥文件、模型、网关或资料包路径，也要在终端导出对应变量。

```bash
O2_KEYPOOL_ENABLED=1 python scripts/verify_live.py
python scripts/verify_live.py --pool-check
```

脚本先自检，再用公开样例执行一次实时审核，在临时数据库中核对结论和用量。密钥缺失或网关返回 401 时打印原因并以状态码 2 跳过。

---

## 故障排查

| 现象 | 原因 | 解决 |
|------|------|------|
| `ModuleNotFoundError: No module named 'streamlit'` | 依赖未安装 | `pip install -r audit_product/requirements.lock` |
| 工作台显示演示模式 | 密钥缺失或路径不可读 | 检查 `O2_LIVE_ENV` / `O2_KEYPOOL_FILE` |
| `密钥文件无法加载` | 文件权限或格式错误 | `chmod 600`，检查键值行格式 |
| 自检 401 / 403 | 密钥不对或已过期 / 账户或模型权限 | 换有效密钥；确认模型已开通 |
| 频繁 429 | 网关限流 | 增加 API 池槽位或调低 `O2_KEY_CONCURRENCY` |
| `Address already in use` | 端口占用 | `O2_PORT=8503 ./scripts/run_demo.sh` |
| 产物加载失败 / 原文 SHA 不匹配 | 旧产物与当前代码依赖不一致 | 用当前代码重新 `build` |
| 缓存不命中 | `.rule-memory/` 被清除 | 正常现象，首次遇规则会重新解读 |
| 模型超时 | 网络或网关慢 | 增大 `O2_KEY_QUEUE_TIMEOUT` |
| 结论异常 / 执行错误 | 需查原始响应 | 看 `.trace.jsonl`；CLI 加 `--debug` |
| `Python 版本不兼容` | Python < 3.12 | 安装 3.12 或 3.13 |
| `conda run: command not found` | 未用 conda | 直接用 `python` |

---

## 可选组件

**Playwright / Chromium**：仅自动化 UI 验收需要（`pip install playwright && playwright install chromium`），日常使用不需要。

**GPU / vLLM 本地推理**：默认调用千问远程 API。如需本地推理，下载 Qwen3.8-27B 到项目根 `Qwen3.8-27B/`，安装 vLLM 启动兼容接口，把 `OPENAI_BASE_URL` 指向该接口、`O2_AUDIT_MODEL` 设为服务发布的模型 ID。当前代码不含本地模型加载逻辑，需自行扩展。

**代理**：中国网络下安装依赖与调用 API 可能需要：

```bash
export https_proxy=http://your-proxy:port http_proxy=$https_proxy
export HTTPS_PROXY=$https_proxy HTTP_PROXY=$https_proxy
```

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
| `O2_AUDIT_MODEL` | `qwen3.7-flash` | 工作台实时审核模型 |
| `O2_OCR_MODEL` | `qwen3.5-ocr` | Agent 的 OCR 模型 |
| `OPENAI_BASE_URL` | `https://maas.qianwenaiapi.com/compatible-mode/v1` | 审核模型的网关地址 |
| `QWEN_OCR_BASE_URL` | `https://maas.qianwenaiapi.com/api/v1` | Agent 的 OCR 网关地址 |
| `O2_KEY_CONCURRENCY` | `4` | 单密钥最大并发请求 |
| `O2_KEY_QUEUE_TIMEOUT` | `65` | 密钥排队超时（秒） |
| `PYTHON_CMD` | `python3` | 启动或安装用的 Python |
| `VENV_DIR` | 仓库内 `.venv/` | 引导脚本的虚拟环境目录 |
| `O2_CONDA_ENV` | `o2` | `--conda` 选择的环境名 |

---

## 附录：移植性审计

2026-12-08 审计发现的硬编码问题及修复记录。

| # | 位置 | 问题 | 修复 |
|---|------|------|------|
| H1 | `audit_agent/tools/key_pool.py` | 密钥路径硬编码家目录 | 新增 `O2_KEYPOOL_FILE` / `O2_LIVE_ENV` 覆盖 |
| H2 | `scripts/run_live.sh` | 脚本直写 `~/.o2_keypool.env` / `~/.o2_live.env` | 由工作台加载项目 `.env` 后解析两个独立路径 |
| M1/M2 | `scripts/run_live.sh`、`run_demo.sh` | 端口 8502 硬编码 | 改为 `${O2_PORT:-8502}` |
| M3 | `scripts/install_locked.sh` | 启动建议硬编码 `conda run -n base` | 全文重写，自动检测 conda/venv/system |
| M4 | `audit_product/services/live.py` | UI 提示与生成命令硬编码路径 | 统一用 `keypool_file()` / `live_env_file()` |
| L1 | `audit_product/pages/help.py` | UI 文案写死 `~/.o2_keypool.env` | 动态调用 `keypool_file()` |
| L2/L3 | 文档 | 启动命令硬编码 conda | 本指南提供通用流程（历史报告不再修改） |

独立发布检出验证（GitHub 发布提交 `5eb4d28`，资料包与运行数据库在检出目录之外）：从项目目录外运行引导脚本新建 venv 并通过 `pip check`；独立检出 Agent 测试 93/93、工作台测试 42/42 通过；外置资料包和密钥路径含空格时正常读取；演示与实时脚本从其它目录启动均返回 HTTP 200。
