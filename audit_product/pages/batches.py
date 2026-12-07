"""Submit batches and show the visitor which rules need attention."""

import streamlit as st

from audit_agent.tools.key_pool import QUEUE_MESSAGE, configured_pool
from audit_product.services.batches import batch_metrics
from audit_product.views.navigation import PAGES, open_results, refresh_guide_when_ready
from audit_product.views.run_result import show_build, show_model_usage
from audit_product.views.widgets import (
    ERRORS, MODES, STATUS_BADGES, attempt_reason, attempt_recovery, completion_ring, confirm_action,
    confirm_calls, demo_notice, display_time, empty_state, metrics as metric_cards, pageable, record_label,
    recover, remaining_time, remember_batch, rule_label, technical, valid_rule_file,
)


def show(service):
    official = service.rule_options()
    options = sorted(official)
    with st.container(key="o2-panel-batch-submit"):
        st.subheader("一次审核多条规则")
        st.caption("工作台会准备每条规则。有公开样例的规则还会给出审核结论。")
        selected = options if st.checkbox(f"选择全部 {len(options)} 条官方规则", value=True) else st.multiselect(
            "选择要审核的规则", options,
            format_func=lambda key: rule_label(*key.split("@", 1), official[key].get("title", "")),
        )
        with st.expander("上传比赛验收用的规则文件"):
            st.caption("选择与本批编号和版本相同的规则文件。内容有误的规则会单独显示，其他规则照常处理。")
            records = st.file_uploader("选择验收规则文件")
            with technical(key="override-template"):
                st.caption("使用不超过 64 MB 的 JSONL。每行一条，填入 rule_id、version 和 rule_text。")
        if service.runs.mode == "demo":
            demo_notice("规则会逐条准备，样例结论来自已有记录。本次不发出正式审核请求。")
        else:
            st.info(f"预计发起 {service.estimate_calls(selected)} 次模型调用，可能产生费用。")
        if not selected:
            st.caption("先选至少一条规则。")
        with st.container(key="o2-danger-submit-batch"):
            if st.button("提交批量审核", type="primary", disabled=not selected) and (
                records is None or valid_rule_file(records)
            ):
                raw = records.getvalue() if records else None
                if service.runs.mode == "live":
                    confirm_calls(service.estimate_calls(selected),
                                  lambda calls: service.submit_build(selected, confirmed_calls=calls, overrides=raw),
                                  key="confirm-build", target="这批审核没有提交。")
                else:
                    confirm_action(
                        "提交这批审核？", f"工作台会在后台逐条处理 {len(selected)} 条规则。",
                        lambda: remember_batch(service.submit_build(selected, overrides=raw)),
                        key="confirm-build", target="这批审核没有提交。", confirm_label="确认并提交",
                        note="你可以离开此页再回来查看。示例审核不会产生正式审核费用。",
                    )
    show_batches(service)


def show_progress(metrics, rows, *, paused=False):
    statuses = (("total", "规则总数", "accent"), ("queued", "等待中", "queued"),
                ("running", "正在处理", "running"), ("succeeded", "已完成", "success"), ("failed", "未完成", "failure"))
    done = metrics["succeeded"] + metrics["failed"]
    total = metrics["total"]
    with st.container(key="o2-panel-batch-progress"):
        completion_ring(done, total)
        metric_cards([(label, metrics[status], tone) for status, label, tone in statuses], key="batch")
        waiting = metrics["queued"] + metrics["running"]
        if waiting and not paused:
            activity = f"正在审核第 {done + 1} 条，共 {total} 条。" if metrics["running"] else f"还有 {waiting} 条规则等待审核。"
            st.caption(f"{activity} {remaining_time(rows, waiting)}")
        if metrics["recovered_claims"]:
            st.info(f"重开后已接着处理 {metrics['recovered_claims']} 条中断的审核。")


@st.fragment(run_every=1)
def monitor_batch(service, batch):
    if st.session_state.get("workbench_page", PAGES["build"]) != PAGES["build"]:
        st.rerun()
    rows = service.snapshot(batch["batch_id"])
    metrics = batch_metrics(rows, batch["execution_mode"])
    if metrics["succeeded"] or metrics["failed"]:
        refresh_guide_when_ready()
    show_batch_details(service, batch, rows, metrics)


def show_batches(service):
    batches = {row["batch_id"]: row for row in service.list_batches()}
    st.subheader("查看批量审核进度")
    if not batches:
        empty_state("还没有批量审核。选择上方规则并点击「提交批量审核」。")
        return
    ids = list(batches)
    indices = {key: len(ids) - index for index, key in enumerate(ids)}
    batch_id = st.selectbox("选择一批审核", ids, key="build_batch_id", format_func=lambda key: (
        f"{record_label(batches[key], indices[key], '批量审核')} · {MODES[batches[key]['execution_mode']]}"
    ))
    batch = batches[batch_id]
    rows = service.snapshot(batch_id)
    mode = batch["execution_mode"]
    metrics = batch_metrics(rows, mode)
    waiting_for_access = mode == "live" and service.runs.mode != "live" and metrics["queued"]
    if waiting_for_access:
        recover("这批正式审核暂停了。", "工作台现在无法使用正式审核服务。",
                ("请现场工作人员检查正式审核设置。", "重开工作台后在这里查看进度。",
                 "也可以先查看这批已经完成的结果。"),
                raw={"批次 ID": batch_id, "原因": "缺少 OPENAI_API_KEY"})
        show_batch_details(service, batch, rows, metrics, paused=True)
    elif metrics["queued"] or metrics["running"]:
        monitor_batch(service, batch)
    else:
        show_batch_details(service, batch, rows, metrics)


def show_batch_details(service, batch, rows, metrics, *, paused=False):
    batch_id = batch["batch_id"]
    show_progress(metrics, rows, paused=paused)
    if batch["execution_mode"] == "live" and metrics["running"] and configured_pool().snapshot().waiting:
        st.info(QUEUE_MESSAGE)
    show_model_usage(batch["execution_mode"], key="build-batch-usage", batch=True,
                     usage=service.model_usage(batch_id) if batch["execution_mode"] == "live" else None)
    if metrics["queued"] or metrics["running"]:
        st.info("这批审核已提交。你可以留在此页看进度，也可以先打开结果。")
    elif metrics["failed"]:
        st.warning(f"这批已处理完。{metrics['failed']} 条未完成，可筛选查看原因或打开结果导出。")
    else:
        st.success("这批审核已完成。打开结果可核对并下载文件。")
    open_results(batch_id, batch=True, label="查看这批结果和下载")
    if retry_result := st.session_state.get(f"retry-result-{batch_id}"):
        message, original, successor = retry_result
        st.success(message)
        technical({"原尝试 ID": original, "后继 ID": successor}, key=f"retry-details-{batch_id}")
    statuses = st.selectbox("按状态筛选", ["全部", "queued", "running", "succeeded", "failed"],
                            format_func=lambda value: STATUS_BADGES.get(value, value), key="build_status_filter")
    filtered = {row["unit_key"]: row for row in rows if statuses == "全部" or row["status"] == statuses}
    pageable([{"规则": rule_label(row["rule_id"], row["rule_version"]), "状态": STATUS_BADGES[row["status"]],
               "原因": attempt_reason(row["error_code"]) if row["status"] == "failed" else ""}
              for row in filtered.values()], f"build-{batch_id}-{statuses}",
             empty="没有符合此状态的规则。可切回「全部」。")
    with technical(key=f"batch-details-{batch_id}"):
        st.json({key: batch[key] for key in ("batch_id", "artifact_id", "artifact_version", "artifact_sha256")})
        pageable([{"单元 ID": row["unit_key"], "尝试 ID": row["attempt_id"], "恢复次数": row["recovery_count"],
                   "恢复时间（UTC）": row["recovered_at"], "错误码": row["error_code"],
                   "原因": row["result"].get("error")} for row in filtered.values()], f"build-tech-{batch_id}-{statuses}")
    # Keep the open rule visible while its retry moves between statuses.
    chooser_key = f"build-unit-{batch_id}-{statuses}"
    choices = dict(filtered)
    if (opened := st.session_state.get(chooser_key)) and opened not in choices:
        choices.update((row["unit_key"], row) for row in rows if row["unit_key"] == opened)
    selected = st.selectbox("选择规则查看处理记录", list(choices), index=None, key=chooser_key,
                            format_func=lambda key: rule_label(choices[key]["rule_id"], choices[key]["rule_version"]))
    if selected is not None:
        show_history(service, batch, selected)


def show_history(service, batch, selected):
    batch_id = batch["batch_id"]
    history = service.history(batch_id, selected)
    pageable([{"处理次数": row["attempt_no"], "状态": STATUS_BADGES[row["status"]],
               "提交时间": display_time(row["created_at"])} for row in history], f"attempts-{batch_id}-{selected}")
    with technical(key=f"attempts-tech-{batch_id}-{selected}"):
        pageable([{"尝试 ID": row["attempt_id"], "上一次尝试": row["retry_of"], "恢复次数": row["recovery_count"],
                   "恢复时间（UTC）": row["recovered_at"], "错误码": row["error_code"],
                   "原因": row["result"].get("error")} for row in history], f"attempts-raw-{batch_id}-{selected}")
    if build := history[-1]["result"].get("build"):
        show_build(build, key=f"history-build-{batch_id}-{selected}")
    failed = {row["attempt_id"]: row for row in history if row["status"] == "failed"}
    if not failed:
        return
    attempt = st.selectbox("选一次未完成的处理", list(failed), key=f"build-failed-{batch_id}-{selected}",
                           format_func=lambda key: f"第 {failed[key]['attempt_no']} 次 · {display_time(failed[key]['created_at'])}")
    attempt_recovery(failed[attempt], failed[attempt]["result"], key=f"attempt-error-{attempt}")
    live = batch["execution_mode"] == "live"
    if st.button("按原文件重试", key=f"retry-{attempt}"):
        previous = next((row["attempt_id"] for row in history if row["retry_of"] == attempt), None)

        def retry():
            successor = service.retry(attempt, confirmed=live)
            message = ("这次处理已有重试记录。可在上方查看进度。" if successor == previous else
                       "已安排重试。可在上方查看进度。")
            st.session_state[f"retry-result-{batch_id}"] = (message, attempt, successor)

        if live:
            confirm_action("重试这条正式审核？", "本次仍用原来的规则和材料。API 池可能换槽重试并产生费用。",
                           retry, key=f"confirm-retry-{attempt}", target="没有安排重试。", confirm_label="确认重试")
        else:
            try:
                retry()
            except ERRORS as error:
                recover("没有安排重试。", "这条处理记录暂时无法重新提交。",
                        ("刷新并查看是否已有重试。", "检查原规则后再试。", "仍然失败时，联系现场支持。"), raw=error)
            else:
                st.rerun()
