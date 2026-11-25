# O2 商品审核 Agent

这是 SHEIN AI 创新挑战赛 O2「AI 商品审核官」的参赛项目。Agent 根据任务指定的规则版本、商品申报和图片做多模态审核，输出结论、适用性、理由和可追溯的材料证据。当前实现 `build` 和 `infer` 两个比赛接口，用 Python 标准库组织流程，默认使用 `qwen3.7-flash` 审核、`qwen3.5-ocr` 识字。[SHEIN 赛题与官方资料包](https://careers.shein.cn/ai-challenge)

## 官方资料与自研代码

| 来源 | 内容 |
| --- | --- |
| 官方 `01_规则包/` | 业务规则原文、总则、规则版本和补充说明 |
| 官方 `02_协议与评分/` | 输入输出协议、评分标准、校验脚本 |
| 官方 `03_公开开发集/` | 公开开发任务、图片、标注和参考答案 |
| 官方 `04_最小对接样例/` | 主办方提供的最小运行样例，早期基线使用这套入口 |
| 自研 [`audit_agent/`](audit_agent/) | 独立审核入口、版本化构建、规则记忆、OCR 分流与回退、证据回填及日志 |
| 自研实验 | 基线复跑、原图与 OCR 对照、提示词与分流迭代、重构后复测，汇总见下文 |

官方资料从赛事官网下载并在本地使用。按官网规则，自研代码和方案可在赛事结束后公开。原资料包的 README 在本地存为 `官方资料包说明.md`。`.gitignore` 排除了官方资料、本地详细实验日志、模型权重、凭据和运行产物。[赛事规则「数据与保密」](https://careers.shein.cn/ai-challenge)

## Agent 的文件调用链

```text
python3 -m audit_agent
└─ __main__.py → cli.py
   ├─ build → artifacts.py
   │  └─ 规则与模型配置 → policy.json + artifact_manifest.json
   └─ infer → pipeline.py
      ├─ rules.py → 复用按版本保存的规则解读
      ├─ prompts.py → 组装当前规则、申报信息与材料
      ├─ client.py → 调用 Flash 审核或 Qwen OCR
      └─ protocol.py → 回填真实材料 ID 和源页码 → 官方校验
```

`build` 默认离线，把规则、模型配置和提示词写入版本化产物。加 `--compile-plans` 可以预先解读规则并将结果一并固化。`infer` 按任务指定的规则编号和版本读取产物。没有预编译解读时，`rules.py` 按规则版本、正文、提示词和模型缓存证据要求，同一规则版本可跨商品复用。

默认分流只对明确需要文字证据的规则先做 OCR。必须看图或材料版式未确定时直接传原图。OCR 文字不足以完成审核时回退原图。模型用材料序号引用证据，程序负责回填真实 ID 和源页码。输出包括 `predictions.jsonl`、审核轨迹和 API 用量日志。[Agent 运行说明](audit_agent/README.md)

## 实验摘要

以下结果按公开开发集的官方口径评分。联合正确要求结论、适用性均正确，且输出合法。小样本单独标注，其余在同一批 64 条上测试。

| 实验 | 做了什么 | 结果 |
| --- | --- | --- |
| 官方样例基线 | 沿用官方入口，用 Max 和 Flash 直接审核原图 | Max 两轮为 49/64 和 48/64，Flash 为 38/64 |
| 原图与 OCR 小样本 | 选 8 条对比原图、纯 OCR、原图加 OCR | 分别为 6/8、4/8、5/8 |
| 原图与 OCR 全量 | 将三种输入方式扩到 64 条，固定 Flash 模型 | 分别为 38/64、29/64、35/64。纯 OCR 容易漏掉视觉证据 |
| 规则记忆与首版分流 | 将规则解读按版本缓存，并动态选择材料输入 | 两条联通测试只解读一次规则。全量 44 条命中缓存，答对 36/64 |
| 规则解读与回退优化 | 要求先列决定性证据，OCR 证据不足时回看原图 | 整体 37/64，涉及组件配对的 R050 从 3/8 提升到 6/8 |
| 四阶段提示与证据输出 | 分别改规则解读、OCR、文字审核和原图审核。模型改用材料序号引用 | 第一轮原图、混合分流、保守分流分别为 41/64、43/64、41/64。第二轮原图为 45/64，保守分流最佳为 **50/64，Q=0.8007** |
| OCR 提示单项对照 | 给 OCR 加上保留原文和遮挡时不补全的指令 | 对照的 8 张图输出文字完全一致，未观察到转录收益 |
| 独立 Agent 入口复测 | 拆出独立 Python 包，沿用模型、提示词和保守分流 | **48/64，Q=0.7673**，2 条执行错误，0 条非法或缺失输出 |

50/64 是开发集上的单轮最佳结果，重构后复测为 48/64。这些结果用于比较开发方案。逐条预测和详细实验记录保存在本地。

## 本地运行

需要 Linux、Python 3.10+、官方 O2 资料包和千问 API 密钥。将密钥设为环境变量 `OPENAI_API_KEY`，再从本仓库根目录运行。`O2_PACK` 指向你本地解压的官方资料包。

```bash
O2_PACK=/path/to/o2-official-materials
export O2_PROTOCOL_DIR="$O2_PACK/02_协议与评分/校验工具"

mkdir -p result
run_dir=$(mktemp -d result/flash-XXXXXX)

python3 -m audit_agent build \
  --rules "$O2_PACK/04_最小对接样例/rules.jsonl" \
  --config "$O2_PACK/04_最小对接样例/config.json" \
  --out "$run_dir/build"

python3 -m audit_agent infer \
  --input "$O2_PACK/03_公开开发集/inputs/audit_inputs.jsonl" \
  --artifacts "$run_dir/build" \
  --out "$run_dir/predictions.jsonl"
```
