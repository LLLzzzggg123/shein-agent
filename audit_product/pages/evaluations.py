"""Select checks and read their reports."""

import streamlit as st

from audit_product.views.widgets import (
    ERRORS, STATUS_BADGES, demo_notice, empty_state, metrics, page_header, pageable,
    recover, technical,
)


CHECK_NAMES = {"quality": "结论检查", "evidence": "证据检查"}
METRIC_NAMES = {
    "all": "样例总数", "correct": "结论与适用性均正确", "accuracy": "结论与适用性均正确的比例",
    "applicability_accuracy": "规则适用性正确率", "label_only_accuracy": "审核结论正确率",
    "machine_review_rate": "机器可独立判断的比例", "machine_accuracy": "机器独立判断的正确率",
    "correct_decisive_coverage": "机器独立判断且正确的比例", "quality": "比赛质量分",
    "error": "处理失败数", "invalid": "结果格式有误数", "missing": "缺少结果数",
    "valid_structure_count": "格式正确的结果数", "extra_or_unidentified_outputs": "找不到对应样例的结果数",
    "citations": "判断依据条数", "text_assessable_citations": "可核对文字的依据数",
    "exact_text_matches": "与参考原文一致的条数", "exact_text_match_rate": "与参考原文一致的比例",
    "region_assessable_citations": "可核对红框的位置数", "matching_regions": "与参考位置一致的条数",
}


def show(service):
    plugins = service.plugins()
    names = {plugin.plugin_id: CHECK_NAMES.get(plugin.plugin_id, f"自定义检查 {index}")
             for index, plugin in enumerate(plugins, 1)}
    page_header("检查审核结果", "用公开样例检查审核结论和判断依据。",
                f"已启用 {sum(plugin.enabled for plugin in plugins)} 项检查", "success",
                help_text="取消勾选并保存后，该项不会随「全部检查」运行。也可以单独选择一项。")
    registry, settings = st.columns([1.6, 1])
    with registry:
        st.subheader("查看检查项目")
        pageable([{"项目": names[plugin.plugin_id], "状态": "🟢 已启用" if plugin.enabled else "⚪ 已停用"}
                  for plugin in plugins], "plugins")
        technical([{"名称": names[plugin.plugin_id], "插件 ID": plugin.plugin_id,
                    "版本": plugin.version, "入口": plugin.entry} for plugin in plugins], key="plugin-registry")
    with settings, st.form("plugin-config"):
        st.subheader("选择要启用的检查")
        enabled = {plugin.plugin_id: st.checkbox(f"启用{names[plugin.plugin_id]}", value=plugin.enabled,
                                                   key=f"enable-check-{plugin.plugin_id}")
                   for plugin in plugins}
        if st.form_submit_button("保存检查设置"):
            try:
                service.configure(enabled)
                st.session_state["checks-saved"] = True
            except ERRORS as error:
                recover("设置没有保存。", "工作台无法更新本地的检查设置。",
                        ("确认勾选了所需项目。", "重新保存一次。", "仍然失败时，请现场支持检查存储权限。"), raw=error)
            else:
                st.rerun()
    if st.session_state.pop("checks-saved", False):
        st.success("已保存检查设置。请选择下方范围并开始检查。")

    st.subheader("按选择运行检查")
    demo_notice("用主办方的公开样例和参考答案检查结果。本次没有正式审核请求。")
    all_checks = "全部检查"
    selected = st.selectbox("选择检查范围", [all_checks, *names], format_func=lambda key: names.get(key, key))
    if st.button("开始检查", type="primary"):
        try:
            with st.spinner("正在核对公开样例，完成后会显示报告…"):
                record = service.run(None if selected == all_checks else [selected])
            st.session_state["evaluation-report"] = record["eval_id"]
            st.success("检查已结束。可以查看各项目的结果并下载报告。")
        except ERRORS as error:
            recover("检查没有开始。", "工作台没能读取样例或所选检查项目。",
                    ("确认公开样例文件齐全。", "选一个已启用的项目再试。", "仍然失败时，联系现场支持。"), raw=error)
    show_reports(service, names)


def show_reports(service, names):
    reports = service.reports()
    if not reports:
        empty_state("还没有检查报告。点击上方「开始检查」生成一份。")
        return
    indices = {key: len(reports) - index for index, key in enumerate(reports)}
    run_id = st.selectbox("选择一份检查报告", reports, key="evaluation-report",
                          format_func=lambda key: f"检查报告 {indices[key]}")
    try:
        record = service.report(run_id)
    except ERRORS as error:
        recover("这份报告打不开。", "已保存的报告可能已移动或损坏。",
                ("试着选择另一份报告。", "重新运行这项检查。", "仍然失败时，联系现场支持。"), raw=error)
        return
    counts = (("已完成", "succeeded", "success"), ("未完成", "failed", "failure"), ("已停用", "disabled", "queued"))
    metrics([(label, sum(row["status"] == status for row in record["plugins"]), tone)
             for label, status, tone in counts], key="plugin-report")
    for index, row in enumerate(record["plugins"], 1):
        plugin_id = row["plugin_id"]
        label = names.get(plugin_id, f"自定义检查 {index}")
        with st.expander(f"{label} · {STATUS_BADGES[row['status']]} · 运行 {row['calls']} 次", expanded=True):
            if report := row["report"]:
                if report["errors"]:
                    recover(f"{label}没有完成。", "这个项目运行时出错，其余检查仍可继续。",
                            ("查看其他已完成的项目。", "检查设置后单独重试这一项。", "也可先停用此项，再运行其余检查。"),
                            raw=report["errors"], key=f"check-error-{plugin_id}")
                else:
                    values = report["metrics"]
                    known = {METRIC_NAMES[key]: value for key, value in values.items() if key in METRIC_NAMES}
                    if known:
                        st.table([{"检查内容": name, "结果": str(value) if value is not None else "暂无"}
                                  for name, value in known.items()])
                    else:
                        st.caption("检查已完成。可下载报告查看详细结果。")
                st.download_button("下载这项检查的报告", data=_report_json(report), file_name=f"{plugin_id}.json",
                                   mime="application/json", key=f"check-download-{plugin_id}", on_click="ignore")
            else:
                st.caption("这项检查已停用，本次没有运行。")
    technical(record, key="check-report-details")


def _report_json(report):
    import json

    return json.dumps(report, ensure_ascii=False, indent=2) + "\n"
