# 迭代 005：HTTP 错误、资料包路径与密钥隔离修复

## 摘要

修复四项影响稳定性和效率的问题：

1. `HTTPError` 处理在 `fp=None` 时抛 `AttributeError`
2. 产品工作台和主 CLI 的资料包路径不一致
3. 产品测试使用 Python 3.11 才有的 `TestCase.enterContext`
4. 无效 API 密钥会在每个任务上重复重试

## 版本

| 项 | 值 |
| --- | --- |
| 日期 | 2026-12-08 |
| 分支 | `fix/http-errors-and-paths` |
| 代码提交 | `e98cb49` |
| 基线 | `agent-framework` |

## 1. HTTPError 处理

位置：`audit_agent/tools/qwen_client.py`

原实现使用 `with error:`，Python 3.10 的 `HTTPError` 在 `fp=None` 时继承的 `_TemporaryFileWrapper.close()` 会抛 `KeyError`/`AttributeError`。该异常不在 `AuditPipeline` 的捕获列表中，可能中断整批审核。

修复：

- 不再使用 `with error:`
- 只有 `error.fp` 非空时才关闭
- 读取网关错误体仍放在受限 `try` 中
- 保留 `http_500` 等错误码和事件记录

## 2. 资料包路径统一

新增 `audit_agent/config.py`：

- `pack_root()`：优先 `O2_PACK`，否则查找 `O2_AI商品审核官_资料包/`，再回退仓库根目录
- `protocol_directory()`：优先 `O2_PROTOCOL_DIR`，否则从 `pack_root()` 推导

主 CLI 和产品服务统一使用这两个函数：

- `audit_agent/cli.py`
- `audit_product/services/rules.py`
- `audit_product/services/runs.py`
- `audit_product/services/versions.py`
- `audit_product/services/evaluations.py`
- `audit_product/services/review.py`

`RunService._snapshot_inputs()` 的路径越界检查现在两侧都使用 `resolve()`，嵌套资料包和符号链接路径不会再误判。

产品工作台在加载服务前读取仓库根目录 `.env`，再解析规则及样例路径。

## 3. Python 3.10 测试兼容

产品测试不再使用 `TestCase.enterContext`。新增：

```text
audit_product/tests/support.py
```

用 `addCleanup(manager.__exit__, ...)` 实现相同的上下文清理行为，替换了：

- `test_workbench.py`
- `test_storage.py`
- `test_key_pool.py`
- `test_extended_workbench.py`

根测试的官方资料路径也改为通过 `pack_root()` 解析。

## 4. 无效密钥隔离

位置：

- `audit_agent/tools/key_pool.py`
- `audit_agent/tools/qwen_client.py`

池模式收到 401 后停用该槽位，并继续尝试其他槽位。重新读取配置可恢复槽位。收到 403 时，仅在当前调用跳过该槽位，其他模型的后续调用仍可使用它。

新增测试：

```text
test_auth_failure_quarantines_slot_until_reload
```

429/限流仍按原有冷却和退避处理。

## 验证

```text
根测试：93/93 通过
产品测试：27/28 通过
```

唯一未通过的是 `test_extended_workbench`：当前环境没有安装 `streamlit`，属于依赖未安装，不是 Python 3.10 兼容问题。安装 `audit_product/requirements.txt` 后应可运行。

离线构建：

```text
62 个规则版本
62 个结构化版本
```

没有调用真实 API 进行完整推理。
