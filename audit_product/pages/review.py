"""Read results, open original material and download saved exports."""

import streamlit as st

from audit_product.services.batches import batch_metrics
from audit_product.views.material import show_material
from audit_product.views.navigation import BUILD_BATCH, REVIEW_BATCH, REVIEW_SINGLE, page_button
from audit_product.views.run_result import LABELS, show_model_usage, show_result, show_result_details, show_verdict
from audit_product.views.widgets import (
    ERRORS, MODES, STATUSES, STATUS_BADGES, demo_notice, display_time, empty_state, metrics as metric_cards,
    page_header, pageable, record_label, recover, remaining_time, rule_label, technical,
)


def show(service, review=None):
    demo = service.mode == "demo"
    page_header("审核工作台", "查看审核结论、核对依据，或下载一批审核的结果。",
                MODES[service.mode], "warning" if demo else "running",
                help_text="从发起页点「查看结果」会打开对应记录。想下载时，选「批量结果与导出」。")
    if review is None:
        show_results(service, None)
        return
    single, multiple, reference = st.tabs(
        [REVIEW_SINGLE, REVIEW_BATCH, "主办方参考"], key="review_tab", on_change="rerun",
    )
    if single.open:
        with single:
            show_results(service, review)
    if multiple.open:
        with multiple:
            show_batch(review)
    if reference.open:
        with reference:
            show_reference(review)


def source_link(rule_id, version, **back):
    page_button("查看这条规则的原文", "rules", key="open-audit-rule",
                requested_rule=(rule_id, version), requested_back=back)


def show_results(service, review):
    tasks = {row["batch_id"]: row for row in service.list_runs()}
    if not tasks:
        empty_state("还没有单条审核结果，可以先审核一条规则。")
        page_button("去审核一条规则", "build", key="review-no-single", primary=True, build_tab="审核一条规则")
        return
    indices = {key: len(tasks) - index for index, key in enumerate(tasks)}
    selected = st.selectbox(
        "选择一次审核", list(tasks), key="review_task_id",
        format_func=lambda key: f"{record_label(tasks[key], indices[key], '单条审核')} · {STATUSES[tasks[key]['status']]}",
    )
    row = tasks[selected]
    if row["status"] in ("queued", "running"):
        monitor_single(service, selected, row["status"])
    result = service.result(row["attempt_id"])
    show_audit(review, review.batches.batch(selected) if review is not None else None, row, result)


@st.fragment(run_every=1)
def monitor_single(service, batch_id, status):
    if any(row["batch_id"] == batch_id and row["status"] != status for row in service.list_runs()):
        st.rerun()


def show_audit(service, batch, row, result):
    if service is not None:
        summary, material = st.columns([1, 1.18])
    else:
        summary = st.container()
    with summary, st.container(key="o2-panel-verdict"):
        show_result(row, result)
        if result.get("audit_unavailable"):
            st.caption("本条规则已经准备好，暂无可用的示例审核结论。")
        batch_id = row["batch_id"]
        back = ({"review_tab": REVIEW_SINGLE, "review_task_id": batch_id} if batch_id.startswith("task-") else
                {"review_tab": REVIEW_BATCH, "review_batch_id": batch_id, f"review-unit-{batch_id}": row["unit_key"]})
        source_link(row["rule_id"], row["rule_version"], **back)
    digest = None
    if service is not None:
        with material, st.container(key="o2-panel-material"):
            st.subheader("查看审核材料")
            show_review_material(service, batch, row, result)
        if result.get("audit"):
            digest = service.audit_sha256(result)
    show_result_details(row, result, batch=batch, digest=digest)


def show_review_material(service, batch, row, result):
    try:
        task, root = service.task(batch, row["unit_key"])
        if task:
            show_material(service, task, root, result.get("audit"), key=row["attempt_id"])
        else:
            empty_state("这条规则没有公开样例材料。可以先查看规则原文。")
    except ERRORS as error:
        recover("审核材料打不开。", "工作台没能读取这次审核所用的文件。",
                ("先看这一条的审核结论。", "核对原来的材料文件是否齐全。", "仍然打不开时，把技术细节交给现场支持。"),
                raw=error, key="review-material-error")


def show_batch(service):
    batches = {row["batch_id"]: row for row in service.batches.list_batches()}
    if not batches:
        empty_state("还没有批量审核结果，可以先发起一批审核。")
        page_button("去提交批量审核", "build", key="review-no-batch", primary=True, build_tab=BUILD_BATCH)
        return
    indices = {key: len(batches) - index for index, key in enumerate(batches)}
    batch_id = st.selectbox("选择一批审核", list(batches), key="review_batch_id",
                            format_func=lambda key: f"{record_label(batches[key], indices[key], '批量审核')} · "
                                                    f"{MODES[batches[key]['execution_mode']]}")
    batch = batches[batch_id]
    rows = service.batches.snapshot(batch_id)
    mode = batch["execution_mode"]
    if mode == "demo":
        demo_notice("样例结论来自已有记录。下方的处理进度来自这次提交。")
    metrics = batch_metrics(rows, mode)
    waiting = metrics["queued"] + metrics["running"]
    if waiting and mode == "live" and service.batches.runs.mode != "live":
        st.warning("正式审核已暂停。请现场工作人员检查正式审核设置，已处理的结果仍可查看。")
    elif waiting:
        done = metrics["total"] - waiting
        st.progress(done / metrics["total"], text=f"已处理 {done} / {metrics['total']} 条。 {remaining_time(rows, waiting)}")
        monitor_review_batch(service, batch_id, [(row["attempt_id"], row["status"]) for row in rows])
    metric_cards([("规则总数", metrics["total"], "accent"), ("已完成", metrics["succeeded"], "success"),
                  ("未完成", metrics["failed"], "failure"), ("已有结论", metrics["audit_records"], "accent")],
                 key="review-batch")
    show_model_usage(mode, key="review-batch-usage", batch=True,
                     usage=service.batches.model_usage(batch_id) if mode == "live" else None)
    if batch["artifact_id"]:
        st.caption("这批审核已使用提交时所选的版本。")
    with technical(key="review-batch-details"):
        st.json({key: batch[key] for key in ("batch_id", "artifact_id", "artifact_version", "artifact_sha256")})
        pageable([{"单元 ID": row["unit_key"], "尝试 ID": row["attempt_id"], "状态": STATUS_BADGES[row["status"]],
                   "准备版本": (row["result"].get("build") or {}).get("artifact_version"),
                   "审核版本": (row["result"].get("audit") or {}).get("artifact_version")}
                  for row in rows], f"review-raw-{batch_id}")
    show_export(service, batch_id, waiting=waiting)
    st.subheader("查看每条规则的结果")
    pageable([{"规则": rule_label(row["rule_id"], row["rule_version"]),
               "处理状态": STATUS_BADGES[row["status"]],
               "审核结论": LABELS[(row["result"].get("audit") or {}).get("label")]
               if row["status"] == "succeeded" else "暂无结论"} for row in rows],
             f"review-rules-{batch_id}")
    members = {row["unit_key"]: row for row in rows}
    chosen = st.selectbox("选择规则查看结果", list(members), index=None, key=f"review-unit-{batch_id}",
                          format_func=lambda key: rule_label(members[key]["rule_id"], members[key]["rule_version"]))
    if chosen is not None:
        row = members[chosen]
        show_audit(service, batch, row | {"workbench_mode": mode}, row["result"])


@st.fragment(run_every=1)
def monitor_review_batch(service, batch_id, states):
    if [(row["attempt_id"], row["status"]) for row in service.batches.snapshot(batch_id)] != states:
        st.rerun()


def show_export(service, batch_id, *, waiting=False):
    selection = f"selected-export-{batch_id}"
    st.subheader("下载审核结果")
    if waiting:
        st.caption("审核还在进行。现在生成的文件只记录此刻的状态。")
    if st.button("生成下载文件", type="primary", key=f"export-{batch_id}"):
        try:
            with st.spinner("正在整理审核和统计记录…"):
                st.session_state[selection] = service.export(batch_id)["export_id"]
            st.success("下载文件已生成。可在下方选择要下载的内容。")
        except ERRORS as error:
            recover("下载文件没有生成。", "工作台没能读取这批审核或保存文件。",
                    ("重新选择这批审核。", "再点一次「生成下载文件」。", "仍然失败时，联系现场支持。"), raw=error)
    exports = {row["export_id"]: row for row in service.exports(batch_id)}
    if not exports:
        empty_state("这批还没有可下载的文件。点击「生成下载文件」开始。")
        return
    indices = {key: len(exports) - index for index, key in enumerate(exports)}
    export_id = st.selectbox("选择已生成的文件", list(exports), key=selection,
                             format_func=lambda key: record_label(exports[key], indices[key], "导出记录"))
    try:
        exported = service.exported(export_id)
        st.caption(f"结果表有 {len(exported['units'])} 条，保留生成文件时的状态。")
        files = (("units.csv", "下载结果表", "text/csv", "逐条查看处理状态。"),
                 ("manifest.json", "下载记录清单", "application/json", "核对这批审核包含哪些记录。"),
                 ("metrics.json", "下载汇总统计", "application/json", "查看处理和结论数量。"),
                 ("predictions.jsonl", "下载审核结论", "application/x-ndjson", "提交给比赛评分工具。"))
        with st.container(key="o2-files-downloads"):
            for column, (filename, label, mime, description) in zip(st.columns(len(files)), files):
                with column, st.container(key=f"o2-export-{filename}"):
                    st.caption(description)
                    st.download_button(label, service.download(export_id, filename), file_name=filename,
                                       mime=mime, key=f"{export_id}-{filename}", on_click="ignore")
        technical({"导出 ID": export_id, "文件名": [item[0] for item in files],
                   "导出时的统计": exported["metrics"]}, key="export-details")
    except ERRORS as error:
        recover("这份下载打不开。", "已保存的文件可能已移动或损坏。",
                ("选择另一份已生成的文件。", "为这批审核重新生成下载文件。", "仍然失败时，联系现场支持。"), raw=error)


def show_reference(service):
    demo_notice("主办方提供了参考结论和材料，可用来核对审核依据。")
    tasks = service.public_tasks()
    if not tasks:
        empty_state("没有可打开的主办方样例。还可以查看已提交的审核结果。")
        page_button("查看单条审核结果", "review", key="reference-empty", primary=True, review_tab=REVIEW_SINGLE)
        return
    ids = sorted(tasks, key=lambda uid: (tasks[uid]["rule_id"], tasks[uid]["rule_version"], uid))
    indices = {key: index for index, key in enumerate(ids, 1)}
    preferred = next((uid for uid in ids if tasks[uid]["rule_id"] == "R005"), ids[0])
    selected = st.selectbox("选择主办方样例", ids, index=None, key="reference_sample",
                            format_func=lambda uid: f"{rule_label(tasks[uid]['rule_id'], tasks[uid]['rule_version'])} · 样例 {indices[uid]}")
    if selected is None:
        empty_state("选择一个样例，即可查看主办方给出的结论和材料。", icon="image_search")
        st.button("打开参考样例", type="primary", on_click=st.session_state.update,
                  kwargs={"reference_sample": preferred})
        return
    try:
        task, directory, audit = service.reference(selected)
        summary, material = st.columns([1, 1.18])
        with summary, st.container(key="o2-panel-reference-verdict"):
            st.subheader("主办方的参考结论")
            show_verdict(audit, key="reference-verdict")
            source_link(task["rule_id"], task["rule_version"], review_tab="主办方参考", reference_sample=selected)
        with material, st.container(key="o2-panel-material-reference"):
            st.subheader("查看参考材料")
            show_material(service, task, directory, audit, key=f"reference-{selected}")
        technical({"样例 ID": selected, "参考结论原文": audit}, key="reference-details")
    except ERRORS as error:
        recover("这个参考样例打不开。", "工作台没能读取主办方的样例文件。",
                ("先选择另一个样例。", "核对比赛资料是否齐全。", "仍然打不开时，联系现场支持。"), raw=error)
