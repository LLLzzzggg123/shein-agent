"""Submit one example or a batch and follow its progress."""

import streamlit as st

from audit_agent.tools.key_pool import QUEUE_MESSAGE, configured_pool
from audit_product.services.runs import AUDIT_UNIT, RULE_ID, RULE_VERSION
from audit_product.views.navigation import BUILD_BATCH, PAGES, open_results, refresh_guide_when_ready
from audit_product.services.batches import total_model_usage
from audit_product.views.run_result import show_build, show_model_usage
from audit_product.views.widgets import (
    ERRORS, MODES, STATUS_BADGES, attempt_recovery, demo_notice, display_time,
    empty_state, page_header, pageable, recover, technical,
)


def show(service, batches_service=None):
    demo = service.mode == "demo"
    page_header("发起审核", "先审核一条规则看效果，也可以一次审核多条规则。",
                MODES[service.mode], "warning" if demo else "running",
                help_text="首次演示可选「审核一条规则」。要交付可下载的结果表，请发起批量审核。")
    if batches_service is None:
        show_single(service)
        return
    from audit_product.pages import batches

    single, multiple = st.tabs(["审核一条规则", BUILD_BATCH], key="build_tab", on_change="rerun")
    if single.open:
        with single:
            show_single(service)
    if multiple.open:
        with multiple:
            batches.show(batches_service)


def show_single(service):
    with st.container(key="o2-panel-single-build"):
        st.subheader("审核遮挡信息补证")
        st.caption(f"用比赛公开样例检查规则 {RULE_ID}（{RULE_VERSION} 版）。")
        if service.mode == "demo":
            demo_notice("工作台会准备规则，并显示已有样例的审核结论。本次没有正式审核费用。")
        else:
            st.info("这次会审核一个公开样例。遇到限流或密钥失效时，API 池可能换槽重试并产生费用。")
        if st.button("开始审核这条规则", type="primary"):
            try:
                with st.spinner("正在安排这条审核…"):
                    st.session_state["submitted_task"] = service.submit()
            except ERRORS as error:
                busy = "已有任务排队或运行" in str(error)
                recover("这条审核没有提交。",
                        "另一条审核仍在处理。" if busy else "工作台没能准备审核所用的规则和材料。",
                        ("先查看下方是否有进行中的审核。", "等它结束后再试一次。", "仍然失败时，联系现场支持。"),
                        raw=error)
        technical({"样例 ID": AUDIT_UNIT}, key="single-setup")
    show_tasks(service)


@st.fragment(run_every=1)
def show_tasks(service):
    if st.session_state.get("workbench_page", PAGES["build"]) != PAGES["build"]:
        st.rerun()
    tasks = service.list_runs()
    st.subheader("最近提交")
    if not tasks:
        empty_state("还没有提交单条审核。点击上方「开始审核这条规则」即可体验。")
        return
    recent = next((row for row in tasks if row["batch_id"] == st.session_state.get("submitted_task")), tasks[0])
    if recent["status"] in ("succeeded", "failed"):
        refresh_guide_when_ready()
    result = service.result(recent["attempt_id"])
    if recent["status"] == "queued":
        st.info("已提交 1 条规则，正在等待开始。")
    elif recent["status"] == "running":
        waiting = recent["workbench_mode"] == "live" and configured_pool().snapshot().waiting
        st.progress(0, text=QUEUE_MESSAGE if waiting else "正在审核第 1 条，共 1 条。完成后会在这里显示入口。")
    elif recent["status"] == "succeeded":
        st.success("这条规则已审核完成，可以查看结论和材料。")
    else:
        attempt_recovery(recent, result, key="recent-attempt-error")
    open_results(recent["batch_id"])
    show_model_usage(recent["workbench_mode"], key="build-single-usage", usage=total_model_usage([result.get("usage")]))
    if build := result.get("build"):
        show_build(build)
    pageable([{"提交时间": display_time(row["created_at"]), "状态": STATUS_BADGES[row["status"]],
               "审核方式": MODES[row["workbench_mode"]]} for row in tasks], "single-tasks")
    technical(tasks, key="single-history-details")
