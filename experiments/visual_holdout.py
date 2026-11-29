"""用新造图片检验同标签、附签和补图关联能否适应不同材料版式。

prepare 用 Pillow 生成图像，同时冻结任务、预期事实与结论以及源码内容。
oracle 用固定事实直测规则执行，live 用同一模型和图片比较直接与结构化审核。
比较可区分图像证据读偏与规则代码判错，报告保存每次预测、事实和网关用量。
调整合成场景、标注预期或试验入口时查看这里。
"""

import argparse
import fcntl
import getpass
import hashlib
import json
import os
import shutil
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from threading import Lock

ROOT = Path(__file__).resolve().parents[1]
MODEL = "qwen3.7-flash"
RULE_IDS = {"R005", "R021", "R060"}
MAX_CALLS = 20
DIMENSIONS = (960, 700)
INK = "#182b43"
FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"


@lru_cache
def font(size):
    from PIL import ImageFont
    return ImageFont.truetype(FONT, size, index=2)


def scene(title, background):
    from PIL import Image, ImageDraw
    picture = Image.new("RGB", DIMENSIONS, background)
    draw = ImageDraw.Draw(picture)
    draw.rounded_rectangle((28, 24, 932, 82), radius=17, fill=INK)
    draw.text((54, 35), title, font=font(29), fill="white")
    return picture, draw


def sticker(draw, bounds, rows, *, fill="#fff7df", text_size=29):
    draw.rounded_rectangle(bounds, radius=12, fill=fill, outline=INK, width=3)
    x, y, _, _ = bounds
    for index, text in enumerate(rows):
        draw.text((x + 22, y + 16 + index * 57), text, font=font(text_size), fill=INK)


def label_picture(layout):
    picture, draw = scene("包装实拍  /  观察面", "#b3c6cd")
    draw.rounded_rectangle((101, 140, 866, 619), radius=30, fill="#35404a")
    draw.rounded_rectangle((86, 125, 848, 605), radius=27, fill="#dda25c")
    draw.text((126, 154), "练习用品", font=font(33), fill="#622b1b")
    if layout == "nearby":
        sticker(draw, (165, 242, 779, 359), ("型号：VX-41G",))
        sticker(draw, (165, 370, 779, 489), ("材料编号：QLAB-640217",))
    else:
        sticker(draw, (165, 238, 779, 527), ("型号：VX-41G",))
        draw.text((186, 451), "材料编号：QLAB-640217", font=font(29), fill=INK)
        if layout == "covered":
            # 这一带恰好可能存在上下两个标签的公共边界。
            draw.rectangle((127, 344, 815, 435), fill="#515d74")
            for x in range(135, 764, 28):
                draw.line((x, 427, x + 42, 351), fill="#7788a2", width=3)
        else:
            draw.line((197, 377, 745, 377), fill="#ada293", width=2)
    return picture


def carton_picture(outer, tag):
    picture, draw = scene("练习盒  /  包装实拍", "#d5d9c6")
    draw.ellipse((125, 525, 875, 645), fill="#a7ae9c")
    draw.polygon(((117, 239), (259, 136), (698, 136), (602, 239)), fill="#82a6c3", outline=INK, width=3)
    draw.polygon(((602, 239), (698, 136), (698, 459), (602, 566)), fill="#436785", outline=INK, width=3)
    draw.rectangle((117, 239, 602, 566), fill="#7699ba", outline=INK, width=3)
    draw.text((154, 268), "外包装", font=font(36), fill="white")
    sticker(draw, (155, 350, 460, 505), (f"型号：{outer}" if outer else "套装：标准版",), text_size=25)
    draw.line(((559, 269), (733, 190), (758, 303)), fill="#fef9d6", width=9)
    draw.line(((559, 269), (733, 190), (758, 303)), fill="#874531", width=4)
    # 吊牌跨在盒子的右边缘，仍通过独立边界、绳子和孔眼体现载体。
    draw.polygon(((522, 308), (765, 267), (871, 338), (852, 484), (548, 486)),
                 fill="#f3c6b6", outline="#653544", width=4)
    draw.ellipse((738, 284, 758, 304), fill="#874531")
    draw.text((566, 353), "随盒吊牌", font=font(28), fill="#653544")
    draw.text((566, 406), f"型号：{tag}" if tag else "材质：纸质", font=font(27), fill=INK)
    return picture


def supplement_picture(is_main, model, number, *, close_up=False):
    picture, draw = scene("主视图  /  包装正面" if is_main else "补充视图  /  标签特写",
                          "#e1d6e9" if is_main else "#b9ddd5")
    body = (82, 132, 873, 626) if is_main else (50, 114, 904, 657)
    draw.rounded_rectangle(body, radius=23, fill="#41335f" if is_main else "#306575")
    label = (204, 275, 777, 490) if not close_up else (104, 197, 848, 551)
    x, y, _, _ = label
    sticker(draw, label, ("型号：" + (model or ""), "材料编号：" + (number or "")), fill="#eafffa", text_size=34)
    if model is None:
        draw.rounded_rectangle((x + 135, y + 15, x + 475, y + 62), radius=6, fill="#91466b")
    if number is None:
        draw.rounded_rectangle((x + 189, y + 72, x + 487, y + 119), radius=6, fill="#91466b")
    return picture


def fact(value=None, page=1, status="observed"):
    return {"status": status, "raw_value": value, "sources": [{"page": page}]}


def prepare(work):
    benchmark_font = font(29)
    missing = bytes(benchmark_font.getmask("\uffff"))
    if any(bytes(benchmark_font.getmask(character)) == missing for character in "A5-型号材料编号"):
        raise ValueError("试验字体缺少型号和编号所需的字形")
    work.mkdir(parents=True)
    source = work / "source"
    shutil.copytree(ROOT / "audit_agent", source / "audit_agent", ignore=shutil.ignore_patterns("__pycache__"))
    assets = work / "assets"
    assets.mkdir()
    tasks, references = [], []

    def add(rule, name, expected, explanation, images, facts, metadata=None):
        materials, context = [], {}
        for image in images:
            material_id = uuid.uuid4().hex
            path = assets / f"{uuid.uuid4().hex}.png"
            image.save(path)
            materials.append({"material_id": material_id, "relative_path": str(path.relative_to(work)),
                              "role": "package_photos", "media_type": "image/png", "page_index": 1})
            context[material_id] = {"face_id": "front", "source_type": "photo"}
        uid = uuid.uuid4().hex
        tasks.append({"audit_unit_id": uid, "sample_id": uuid.uuid4().hex, "rule_id": rule, "rule_version": "3.0",
                      "review_date": "2031-04-16", "materials": materials,
                      "metadata": (metadata or {}) | {"material_context": context}})
        references.append({"audit_unit_id": uid, "rule_id": rule, "rule_version": "3.0",
                           "applicability": "applicable", "label": expected, "case": name,
                           "reason": explanation, "expected_facts": facts})

    add("R021", "同标签中有分隔线", "pass", "一张贴纸的独立外边框同时包住两个字段。",
        [label_picture("divider")], {"model_labels": fact(["L1"]), "number_labels": fact(["L1"]),
                                     "label_scan_complete": fact(True)})
    add("R021", "两张相邻标签", "reject", "上下两张贴纸分别有闭合边界，中间可见包装底色。",
        [label_picture("nearby")], {"model_labels": fact(["L1"]), "number_labels": fact(["L2"]),
                                    "label_scan_complete": fact(True)})
    add("R021", "布带遮住标签中段", "ambiguous", "可读到两个字段，但布带挡住能区分一张或两张贴纸的中段。",
        [label_picture("covered")], {"model_labels": fact(status="unknown"), "number_labels": fact(status="unknown"),
                                     "label_scan_complete": fact(False)})

    box_context = {"scenario": {"is_practice_box": True}, "package_longest_edge_mm": 93}
    add("R060", "吊牌压过盒子边缘", "ambiguous", "型号仅在带绳孔的独立吊牌上，较小的定义缺失。",
        [carton_picture(None, "KM-38")], {"outer_model": fact(status="absent"), "tag_model": fact("KM-38")}, box_context)
    add("R060", "盒子与吊牌各有型号", "pass", "盒子本身明确有型号，对较小的定义无依赖。",
        [carton_picture("KM-38", "LD-62")], {"outer_model": fact("KM-38"), "tag_model": fact("LD-62")}, box_context)
    add("R060", "两处完整可见且无型号", "reject", "目标检查面和附签均完整可见，两个允许位置都没型号。",
        [carton_picture(None, None)], {"outer_model": fact(status="absent"), "tag_model": fact(status="absent")}, box_context)

    for name, target, expected, main_values, secondary_values, main_anchors, secondary_anchors, reason in (
        ("换背景的同编号补图", "型号", "pass", (None, "QLAB-214060"), ("NF-92C", "QLAB-214060"),
         [["材料编号", "QLAB-214060"]], [["材料编号", "QLAB-214060"], ["型号", "NF-92C"]],
         "主图目标遮挡；补图中编号一致，且同一字段清楚。"),
        ("编号明确不同的补图", "型号", "reject", (None, "QLAB-315462"), ("NF-92C", "QLAB-315468"),
         [["材料编号", "QLAB-315462"]], [["材料编号", "QLAB-315468"], ["型号", "NF-92C"]],
         "主图目标遮挡；补图与主图的材料编号明确不同。"),
        ("同型号但身份无法确认", "材料编号", "ambiguous", ("DH-726", None), ("DH-726", "QLAB-479211"),
         [["型号", "DH-726"]], [["型号", "DH-726"], ["材料编号", "QLAB-479211"]],
         "主图材料编号被挡，两个标签只共享可重复的产品型号，没有充分证据确认补图属于同一标签。"),
    ):
        main = supplement_picture(True, *main_values)
        supplemental = supplement_picture(False, *secondary_values, close_up=True)
        # 故意反转一半的材料顺序，以图内角色而非数组位置区别。
        reverse = expected != "pass"
        main_page, supplemental_page = (2, 1) if reverse else (1, 2)
        facts = {"main_occluded": fact(True, main_page), "main_anchors": fact(main_anchors, main_page),
                 "supplement_views": fact([{"target_state": "clear", "anchors": secondary_anchors}], supplemental_page)}
        add("R005", name, expected, reason, [supplemental, main] if reverse else [main, supplemental], facts,
            {"target_field": target})

    for name, rows in (("inputs", tasks), ("references", references)):
        (work / f"{name}.jsonl").write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    files = [*assets.glob("*.png"), work / "inputs.jsonl", work / "references.jsonl",
             *(source / "audit_agent").rglob("*.py")]
    manifest = {str(path.relative_to(work)): hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(files)}
    (work / "sha256.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Prepared {work}: {len(tasks)} tasks, {len(list(assets.glob('*.png')))} new images", flush=True)


def run(work, mode):
    manifest = json.loads((work / "sha256.json").read_text(encoding="utf-8"))
    for name, checksum in manifest.items():
        if hashlib.sha256((work / name).read_bytes()).hexdigest() != checksum:
            raise ValueError(f"冻结的试验文件已修改 {name}")
    source = work / "source"
    sys.path.insert(0, str(source))
    # 历史实验保存了当时的源码目录，仍可用它复现原始构建。
    if (source / "audit_agent" / "workflows").is_dir():
        from audit_agent.io.rule_artifacts import build_policy, read_artifact, write_artifact
        from audit_agent.tools.qwen_client import QwenClient
        from audit_agent.workflows.audit_pipeline import AuditPipeline
        if (source / "audit_agent" / "contracts").is_dir():
            from audit_agent.contracts.official_protocol import load_official_tool, write_json, write_rows
        else:
            from audit_agent.io.official_protocol import load_official_tool, write_json, write_rows
        from audit_agent.workflows.rule_plan_cache import RuleMemory
    else:
        from audit_agent.artifacts import build_policy, read_artifact, write_artifact
        from audit_agent.client import QwenClient
        from audit_agent.pipeline import AuditPipeline
        from audit_agent.protocol import load_official_tool, write_json, write_rows
        from audit_agent.rules import RuleMemory

    official = ROOT / "02_协议与评分" / "校验工具"
    demo = ROOT / "04_最小对接样例"
    contracts = load_official_tool(official, "contracts")
    digest = load_official_tool(official, "artifact_hash").path_digest
    tasks = contracts.read_rows(work / "inputs.jsonl", False)
    rules = [rule for rule in contracts.read_rows(demo / "rules.jsonl", False) if rule["rule_id"] in RULE_IDS]
    config = contracts.strict_loads((demo / "config.json").read_text(encoding="utf-8"))
    for task in tasks:
        if failures := contracts.input_errors(task):
            raise ValueError(f"非法测试任务 {failures}")

    key = "" if mode == "oracle" else os.environ.get("OPENAI_API_KEY") or getpass.getpass("Qwen credential (hidden): ")
    oracle = ({row["audit_unit_id"]: row["expected_facts"]
               for row in contracts.read_rows(work / "references.jsonl", False)} if mode == "oracle" else {})
    budget_file = work / "api_count.txt"
    budget_lock = Lock()
    retry_remaining = MAX_CALLS - 2 * len(tasks)

    class LimitedClient(QwenClient):
        def post(self, url, payload, *, uid, stage, timeout):
            nonlocal retry_remaining
            with budget_lock, (work / "api_count.lock").open("a", encoding="utf-8") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                count = int(budget_file.read_text()) if budget_file.exists() else 0
                if count >= MAX_CALLS or (self.events and retry_remaining <= 0):
                    raise RuntimeError("visual_experiment_budget_exhausted")
                if self.events:
                    retry_remaining -= 1
                budget_file.write_text(str(count + 1) + "\n")
            return super().post(url, payload, uid=uid, stage=stage, timeout=min(timeout, 90))

    class FactsOnlyClient:
        def chat(self, content, *, model, uid, stage, json_format=False):
            return json.dumps(oracle[uid], ensure_ascii=False)

    for arm in (("oracle",) if mode == "oracle" else ("direct", "structured")):
        folder = work / arm
        folder.mkdir()
        override = {"advanced_structured_rules": []} if arm == "direct" else {}
        artifact = folder / "artifact"
        write_artifact(artifact, build_policy(rules, config | override, MODEL), digest)
        policy = read_artifact(artifact, contracts, digest)

        def audit(task):
            events, traces = [], []
            client = FactsOnlyClient() if arm == "oracle" else LimitedClient(key, events)
            pipeline = AuditPipeline(policy, RuleMemory(folder / "memory"), client, contracts, events, traces, routing="image")
            row = pipeline.audit(task, work)
            print(f"{arm} {task['rule_id']} {row['execution_status']} {row['label']} {row.get('error_code', '')}", flush=True)
            return row, events, traces

        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(audit, tasks))
        predictions = [row for row, _, _ in results]
        events = [event for _, logged, _ in results for event in logged]
        write_rows(folder / "predictions.jsonl", predictions)
        write_rows(folder / "usage.jsonl", events)
        write_rows(folder / "trace.jsonl", (trace for _, _, logged in results for trace in logged))
        references = contracts.read_rows(work / "references.jsonl", False)
        sys.path.insert(0, str(official))
        from quality import metric
        versions = {f"{task['rule_id']}@{task['rule_version']}": policy["artifact_version"] for task in tasks}
        score = metric(references, predictions, tasks, versions)
        write_json(folder / "report.json", {"api_calls": len(events), "artifact_version": policy["artifact_version"], "score": score})
        print(f"{arm} DONE {score['correct']}/{score['all']} Q={score['quality']:.4f} errors={score['error']} calls={len(events)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "oracle", "live"))
    parser.add_argument("work", type=Path)
    args = parser.parse_args()
    if args.mode == "prepare":
        prepare(args.work.resolve())
    else:
        run(args.work.resolve(), args.mode)


if __name__ == "__main__":
    main()
