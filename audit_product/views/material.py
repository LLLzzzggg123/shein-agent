"""Preview the exact image page and draw only protocol-valid bounding boxes."""

from io import BytesIO

import streamlit as st
from PIL import Image, ImageDraw

from audit_product.views.audit_copy import evidence_fact
from audit_product.views.theme import EVIDENCE_RED
from audit_product.views.widgets import empty_state, reason_text, recover, technical


MATERIAL_ROLES = {
    "product_review_sheet": "商品审核表", "qualification_report": "资质报告",
    "product_image": "商品图片", "review_sheet": "审核表", "certificate": "证书",
    "main_view": "商品主图", "supplementary_material": "补充材料",
    "certificate_pages": "证书页", "package_photos": "包装照片",
}


def mark_regions(image_bytes, boxes):
    with Image.open(BytesIO(image_bytes)) as source:
        image = source.convert("RGB")
    draw = ImageDraw.Draw(image)
    width, height = image.size
    for x1, y1, x2, y2 in boxes:
        draw.rectangle((round(x1 * (width - 1)), round(y1 * (height - 1)),
                        round(x2 * (width - 1)), round(y2 * (height - 1))),
                       outline=EVIDENCE_RED, width=max(2, width // 300))
    return image


def show_material(service, task, directory, audit, *, key):
    evidence = (audit or {}).get("evidence", [])
    pages, grouped, unmatched = service.materials(task, evidence)
    if unmatched:
        recover("有些判断依据无法打开。", "结果提到的材料页不在这次审核的材料里。",
                ("先查看下面能打开的材料。", "核对送审时的文件是否齐全。", "请现场支持核对技术细节。"),
                raw={"缺少的材料和页码": unmatched}, key=f"missing-materials-{key}")
    if not pages:
        empty_state("这条审核没有可预览的材料。可以先核对审核理由和规则原文。")
        return
    options = sorted(pages, key=lambda item: not grouped[item])
    numbers = {material_id: index for index, material_id in enumerate(dict.fromkeys(item[0] for item in options), 1)}

    def label(item):
        name = MATERIAL_ROLES.get(pages[item]["role"], "材料")
        return f"{name} {numbers[item[0]]} · 第 {item[1]} 页"

    selected = st.selectbox("选择材料和页码", options, format_func=label, key=f"material-{key}")
    entries = grouped[selected]
    boxes = [item["bbox"] for item in entries if service.contracts.bbox_ok(item.get("bbox"))]
    for fact in dict.fromkeys(evidence_fact(item["fact"]) for item in entries):
        reason_text(fact)
    if not entries:
        st.caption("这页没有被列为判断依据。")
    if entries and len(entries) > len(boxes):
        st.warning("部分或全部依据只能定位到整页。请结合理由查看原图。")
    try:
        data = service.image(directory, pages[selected])
        st.image(mark_regions(data, boxes), caption=label(selected), width="content")
        if boxes:
            st.caption("红框标出了判断依据在图上的位置。")
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        recover("这页材料打不开。", "图片可能缺失或格式无法读取。",
                ("试着选择另一页材料。", "核对这次审核使用的原文件。", "仍然打不开时，把技术细节交给现场支持。"),
                raw=error, key=f"material-error-{key}")
    technical({"材料": pages[selected], "判断依据记录": entries}, key=f"material-details-{key}")
