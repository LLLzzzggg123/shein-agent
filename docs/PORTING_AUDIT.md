# 项目移植性审计报告

生成日期：2026-12-08

## 问题统计

| 严重度 | 数量 | 已修复 | 说明 |
|--------|------|--------|------|
| 高 (H) | 2 | 2 | 密钥文件路径硬编码家目录，无环境变量覆盖 |
| 中 (M) | 4 | 4 | conda 硬编码、端口硬编码、脚本提示语硬编码 |
| 低 (L) | 3 | 2 | 文档中的 conda 引用、UI 文案中的 ~ 路径 |

## 问题清单

### 高严重度

| # | 位置 | 类别 | 问题 | 修复方案 | 修复位置 | 状态 |
|---|------|------|------|----------|----------|------|
| H1 | `audit_agent/tools/key_pool.py:255` | KEY_PATH | `Path.home() / ".o2_keypool.env"` 硬编码家目录 | 新增 `O2_KEYPOOL_FILE` / `O2_LIVE_ENV` 环境变量覆盖 | `audit_agent/tools/key_pool.py:255-256,72-73` | ✅ 已修复 |
| H2 | `scripts/run_live.sh:6,8` | KEY_PATH | Shell 脚本直接写 `~/.o2_keypool.env` / `~/.o2_live.env` | 由工作台加载项目 `.env` 后解析两个独立的密钥路径 | `scripts/run_live.sh:6,9` | ✅ 已修复 |

### 中严重度

| # | 位置 | 类别 | 问题 | 修复方案 | 修复位置 | 状态 |
|---|------|------|------|----------|----------|------|
| M1 | `scripts/run_live.sh:23` | PORT | 端口 8502 硬编码 | 改为 `${O2_PORT:-8502}` | `scripts/run_live.sh:25` | ✅ 已修复 |
| M2 | `scripts/run_demo.sh:7` | PORT | 端口 8502 硬编码 | 同上 | `scripts/run_demo.sh:8` | ✅ 已修复 |
| M3 | `scripts/install_locked.sh:92` | ENV | 启动建议硬编码 `conda run -n base` | 自动检测 conda/venv/system 环境 | `scripts/install_locked.sh` 全文重写 | ✅ 已修复 |
| M4 | `audit_product/services/live.py:22-38` | KEY_PATH | `KEY_SETUP_COMMAND` 和 `add_slot_command()` 中路径硬编码 | 统一使用 `keypool_file()` / `live_env_file()`，生成命令时引用路径 | `audit_product/services/live.py:26-56` | ✅ 已修复 |

### 低严重度

| # | 位置 | 类别 | 问题 | 修复方案 | 修复位置 | 状态 |
|---|------|------|------|----------|----------|------|
| L1 | `audit_product/pages/api_pool.py:94` | UI_TEXT | UI 说明文字写死 `~/.o2_keypool.env` | 改为动态调用 `keypool_file()` | `audit_product/pages/api_pool.py:9,94` | ✅ 已修复 |
| L2 | `audit_product/README.md:6` | DOCS | 启动命令硬编码 conda | 新增 `docs/PORTING.md` 完整部署指南 | `docs/PORTING.md` | ✅ 已修复 |
| L3 | `docs/RUNBOOK.md` 多处 | DOCS | 操作手册中 `conda run -n base` 贯穿全文 | 历史文档保留，PORTING.md 提供通用指南 | — | ⚠️ 不修改（历史文档） |

## 已正确处理的方面

以下方面设计合理，无需修改：

1. **工作区路径推导**：`audit_agent/config.py` 的 `ROOT = Path(__file__).resolve().parent.parent` 和 `pack_root()` 使用 `__file__` 相对路径 + `O2_PACK` 环境变量覆盖。
2. **数据库路径**：`audit_product/app.py:59` 使用 `O2_PRODUCT_DB` 环境变量覆盖，默认为 `WORKSPACE / "var" / "product" / "product.sqlite"`。
3. **协议目录**：`protocol_directory()` 支持 `O2_PROTOCOL_DIR` 环境变量。
4. **数据耦合**：所有对 `01_规则包`、`02_协议与评分`、`03_公开开发集`、`04_最小对接样例` 的引用均通过 `pack_root()` 解析，workspace 相对。
5. **测试路径**：所有测试文件的 `ROOT`/`PACK`/`WORKSPACE` 均使用 `Path(__file__).resolve()` 推导。
6. **模型路径**：未发现 Qwen3.8-27B 模型目录的硬编码引用（该目录仅存在于项目根目录中，代码不引用）。
7. **代理/网络**：代码中无代理环境变量硬编码，pip/streamlit 自行处理。
8. **Playwright/Chromium**：仅出现在验收报告文档中，不在运行代码中。
9. **GPU/vLLM**：代码中无 GPU 或 vLLM 的硬编码依赖。

## 独立发布检出验证

基线为 GitHub `agent-framework` 代码提交 `d133924`。资料包和运行数据库位于检出目录之外。演示回放使用仓库已有的 `audit_product/demo_data/`。

| 测试项 | 实测结果 |
| --- | --- |
| 从项目目录之外运行引导脚本 | 新建 Python 3.13.5 venv，安装锁定依赖，`pip check` 通过 |
| 独立检出的 Agent 测试 | 93/93 通过 |
| 独立检出的工作台测试 | 42/42 通过 |
| 外置资料包和密钥路径带空格 | 规则与样例正常读取，单密钥回退和密钥池切换通过 |
| 生成密钥配置命令 | 带空格和引号的合法文件名可写入，测试密钥文件权限为 `0600` |
| 演示和实时启动脚本 | 从其它目录启动，两者的自定义本机端口均返回 HTTP 200 |

这轮在 Linux x86_64 上验证。实时启动冒烟使用测试占位密钥，网关连接和付费审核另按部署指南自检。

## 修改文件清单

| 文件 | 改动类型 | 对应问题 |
|------|----------|----------|
| `audit_agent/tools/key_pool.py` | 修改 | H1 |
| `audit_product/services/live.py` | 修改 | M4 |
| `audit_product/pages/api_pool.py` 或发布版 `pages/help.py` | 修改 API 池入口的文件提示 | L1 |
| `scripts/run_live.sh` | 修改 | H2, M1 |
| `scripts/run_demo.sh` | 修改 | M2 |
| `scripts/install_locked.sh` | 重写 | M3 |
| `scripts/bootstrap_fresh.sh` | 新增 | — |
| `docs/PORTING.md` | 新增 | L2 |
| `docs/PORTING_AUDIT.md` | 新增 | — |
