"""Compare versions and choose which rules new audits will use."""

import streamlit as st

from audit_product.services.review import ReviewService
from audit_product.storage import open_database
from audit_product.views.navigation import open_results
from audit_product.views.widgets import (
    ERRORS, confirm_action, confirm_calls, demo_notice, display_time, empty_state, metrics as metric_cards,
    page_header, pageable, record_label, recover, remember_batch, rule_label, technical,
)


COMPARE_TAB = "比较审核结果"
SWITCH_TAB = "采用版本与恢复旧版"


def show(service):
    active = service.active()
    expected = active["artifact_id"] if active else None
    page_header("比较与切换版本", "先比较审核结果，再决定新审核要使用哪个版本。",
                "已选好使用的版本" if active else "还未选用版本", "success" if active else "queued",
                help_text="恢复旧版只影响接下来提交的审核。已完成的结果和以前导出的文件都可以照常查看。")
    pair = service.demo_pair() or {}
    history = service.history()
    if active:
        with st.container(key="o2-panel-version-pointer"):
            st.subheader("新审核使用的版本")
            st.write(version_name(active, pair))
            technical(active, key="active-version-details")
    if notice := st.session_state.get("version_notice"):
        message, artifact = notice
        st.success(message)
        technical(artifact, key="version-change-details")

    comparison, switching = st.tabs([COMPARE_TAB, SWITCH_TAB], key="versions_tab", on_change="rerun")
    if comparison.open:
        with comparison:
            show_comparison(service, active)
    if switching.open:
        with switching:
            if service.batches.runs.mode == "demo":
                show_demo_switch(service, expected, pair)
            if active:
                show_infer(service, active, pair)
            elif service.batches.runs.mode == "live":
                empty_state("还未选用版本。先登记并选用首个版本。")
                st.button("去登记正式版本", type="primary", on_click=st.session_state.update,
                          kwargs={"versions_tab": COMPARE_TAB, "formal-version": True})
            show_rollback(service, expected, history, pair)


def version_name(artifact, pair):
    roles = {pair.get("baseline"): "演示原版", pair.get("candidate"): "演示新版"}
    return roles.get(artifact["artifact_id"]) or f"正式版本 · {display_time(artifact['created_at'])}"


def show_comparison(service, active):
    st.subheader("比较两套历史结果")
    demo_notice("用主办方公开样例，看看换用新版后哪些判断变好了、哪些出现新问题。")
    if st.button("开始历史比较", type="primary"):
        try:
            with st.spinner("正在逐条对照两套结果…"):
                st.session_state["historical_comparison"] = service.historical_comparison()
        except ERRORS as error:
            recover("历史比较没有完成。", "工作台没能读取完整的历史结果或参考答案。",
                    ("检查比赛资料是否齐全。", "补齐文件后再比一次。", "仍然失败时，联系现场支持。"), raw=error)
    if metrics := st.session_state.get("historical_comparison"):
        st.success("已比较完成。可以核对差异，再到版本切换页继续演示。")
        st.button("去查看版本切换", on_click=st.session_state.update, kwargs={"versions_tab": SWITCH_TAB})
        changes = ReviewService(service.batches).public_tasks()
        show_changes(metrics, "public-comparison", changes)
    else:
        empty_state("还没有比较记录。点击上方「开始历史比较」查看差异。")
    panel = st.expander("登记并检查正式版本", key="formal-version", on_change="rerun")
    if panel.open:
        with panel:
            show_formal(service, active)


def show_formal(service, active):
    active_id = active["artifact_id"] if active else None
    st.caption("首次可直接采用已登记的版本。之后须对照当前版本，检查新版是否符合比赛要求。")
    with st.form("register-artifact"):
        directory = st.text_input("新版本的本机文件夹")
        if st.form_submit_button("登记这个版本"):
            try:
                with st.spinner("正在读取并检查版本文件…"):
                    artifact = service.register(directory, parent_id=active_id)
                st.session_state["formal_artifact"] = artifact["artifact_id"]
                st.success("已登记这个版本。可在下方选择并继续。")
            except ERRORS as error:
                recover("版本没有登记。", "所选文件夹无法读取，或缺少可用的版本文件。",
                        ("确认文件夹在工作台所在的电脑上。", "核对里面的版本文件是否齐全。", "选好后再登记一次。"), raw=error)
    # Populate the chooser from the existing registry so records created before
    # this interface change are available without pasting their database IDs.
    with open_database(service.batches.db) as db:
        registered = {row["artifact_id"]: dict(row) for row in db.execute(
            "SELECT * FROM artifacts ORDER BY rowid DESC"
        )}
    if not registered:
        empty_state("还没有登记版本。用上方表单登记第一份。")
        return
    ids = list(registered)
    indices = {key: len(ids) - index for index, key in enumerate(ids)}
    artifact_id = st.selectbox("选择已登记的版本", ids, index=None, key="formal_artifact",
                               format_func=lambda key: record_label(registered[key], indices[key], "版本"))
    if not artifact_id:
        return
    with technical(key="registered-version-details"):
        st.json(registered[artifact_id])
        st.caption("比较目录包含 repair 和 protected 两组文件，每组包含 .inputs.jsonl、"
                   ".references.jsonl、.baseline.jsonl 和 .candidate.jsonl。")
    if active_id:
        bundle = st.text_input("保存比赛比较资料的本机文件夹")
        if st.button("检查新版是否符合要求", disabled=not bundle):
            try:
                with st.spinner("正在对照待修正和原本正确的样例…"):
                    service.assess(active_id, artifact_id, bundle)
                st.success("已检查完成。请查看下方结论。")
            except ERRORS as error:
                recover("新版检查没有完成。", "比较文件不完整，或与当前版本和所选新版不匹配。",
                        ("确认已经选对新版。", "核对两组比较资料的八个文件。", "修正文件后重新检查。"), raw=error)
        show_assessment(service, artifact_id)
    if st.button("采用这个正式版本"):
        activate(service, artifact_id, active_id, "所选正式版本")


def show_assessment(service, artifact_id):
    try:
        evidence = service.assessment(artifact_id)
        if not evidence:
            return
        report = evidence["comparison"]
        st.write("这个版本通过了检查，可以采用。" if report["promotion_eligible"] else
                 "这个版本未通过检查，请先核对下方的差异。")
        samples = ReviewService(service.batches).public_tasks()
        for name, label in (("repair", "应修正的样例"), ("protected", "应保持正确的样例")):
            st.markdown(f"**{label}**")
            show_changes(report[name], f"assessment-{name}", samples)
        if report["new_execution_failure_ids"]:
            st.warning(f"新版有 {len(report['new_execution_failure_ids'])} 条审核没有完成。")
        technical(evidence, key="formal-assessment")
    except ERRORS as error:
        recover("检查结果打不开。", "工作台没能读取已保存的比较记录。",
                ("确认选择的是要检查的版本。", "重新检查该版本。", "仍然失败时，联系现场支持。"), raw=error)


def show_changes(metrics, key, samples):
    groups = (("new_errors", "新增错误", "failure"), ("fixed", "已修正", "success"),
              ("unchanged", "未变化", "queued"))
    metric_cards([(label, len(metrics[field]), tone) for field, label, tone in groups], key=key)
    names = {uid: f"{rule_label(row['rule_id'], row['rule_version'])} · 样例 {index}"
             for index, (uid, row) in enumerate(sorted(samples.items()), 1)}
    pageable([{"样例": names.get(uid, f"比较记录 {index}"), "变化": label}
              for field, label, _ in groups for index, uid in enumerate(metrics[field], 1)], key,
             empty="两套结果里没有共同样例可比较。")
    technical(metrics, key=f"compare-raw-{key}")


def show_demo_switch(service, expected, pair):
    st.subheader("体验版本切换")
    demo_notice("用两份演示规则体验采用新版，以及如何恢复旧版。")
    if st.button("准备演示原版和新版", type="primary" if not pair else "secondary"):
        try:
            with st.spinner("正在准备两份演示规则…"):
                pair = service.prepare_demo()
            st.success("演示版本已备好。先采用演示原版，再切换到新版。")
        except ERRORS as error:
            recover("演示规则没有准备好。", "工作台没能读取或保存演示规则。",
                    ("确认官方规则可以打开。", "再次准备演示版本。", "仍然失败时，联系现场支持。"), raw=error)
    if not pair:
        empty_state("还没有演示版本。点击「准备演示原版和新版」开始。")
        return
    options = (("baseline", "演示原版", expected is None, "采用演示原版", "请先采用原版。"),
               ("candidate", "演示新版", expected == pair["baseline"], "采用演示新版", "采用原版后可切换到新版。"))
    for column, (role, label, allowed, button_label, instruction) in zip(st.columns(2), options):
        artifact_id = pair[role]
        artifact = service.artifact(artifact_id)
        with column, st.container(key=f"o2-panel-version-{role}"):
            st.subheader(label)
            st.caption("正在使用" if artifact_id == expected else instruction)
            technical(artifact, key=f"demo-version-{role}")
            if st.button(button_label, disabled=not allowed):
                activate(service, artifact_id, expected, label)


def activate(service, artifact_id, expected, label):
    try:
        with st.spinner("正在核对版本文件并更新选择…"):
            service.activate(artifact_id, expected=expected)
        artifact = service.artifact(artifact_id)
    except ERRORS as error:
        recover("没有采用这个版本。", "版本可能不符合比赛要求、文件无法读取，或当前版本已改变。",
                ("核对现在正在使用的版本。", "若是新版，先完成比赛要求的检查。", "确认无误后重新选择并采用。"), raw=error)
    else:
        st.session_state["version_notice"] = (f"已采用{label}。接下来提交的审核会使用这个版本。", artifact)
        st.rerun()


def show_infer(service, active, pair):
    st.subheader("用当前版本发起审核")
    artifact_id = active["artifact_id"]
    try:
        options = service.infer_options(artifact_id)
    except ERRORS as error:
        recover("无法列出可审核的规则。", "工作台没能核对当前版本的文件。",
                ("检查当前版本文件是否齐全。", "如果有可用的旧版本，可以恢复后继续。",
                 "仍然失败时，把技术细节交给现场支持。"), raw=error)
        return
    preferred = ["R005@3.0"] if "R005@3.0" in options else options[:1]
    chosen = st.multiselect("选择要审核的规则", options, default=preferred, key=f"infer-{artifact_id}",
                            format_func=lambda key: rule_label(*key.split("@", 1)))
    if st.button("用这个版本审核", disabled=not chosen):
        if service.batches.runs.mode == "live":
            confirm_calls(len(chosen),
                          lambda calls: service.batches.submit_infer(
                              chosen, expected_artifact_id=artifact_id, confirmed_calls=calls
                          ), key="confirm-infer", target="这批审核没有提交。")
        else:
            try:
                with st.spinner("正在为所选版本安排审核…"):
                    remember_batch(service.batches.submit_infer(chosen, expected_artifact_id=artifact_id))
            except ERRORS as error:
                recover("这批审核没有提交。", "当前版本可能刚被更改，或所选规则没有相应样例。",
                        ("核对当前版本。", "重新选择有样例的规则。", "确认后再提交一次。"), raw=error)
    if (last := st.session_state.get("last_batch", "")).startswith("infer-"):
        batch = service.batches.batch(last)
        artifact = service.artifact(batch["artifact_id"])
        st.success(f"审核已提交，使用的是{version_name(artifact, pair)}。可直接打开这批结果。")
        open_results(last, batch=True, label="查看用这个版本提交的结果")
        technical({"批次 ID": last, "所用版本": artifact}, key="infer-binding-details")


def show_rollback(service, expected, history, pair):
    st.subheader("查看切换记录或恢复旧版")
    targets = {row["artifact_id"]: row for row in reversed(history) if row["artifact_id"] != expected}
    if targets:
        selected = st.selectbox("选择要恢复的旧版", list(targets),
                                format_func=lambda key: version_name(targets[key], pair))
        with st.container(key="o2-danger-rollback"):
            if st.button("恢复所选旧版", type="primary"):
                confirm_action(
                    "恢复这个旧版本？", f"新的审核将使用你选的版本（{version_name(targets[selected], pair)}）。",
                    lambda: rollback(service, selected, expected),
                    key="confirm-rollback", target="没有恢复旧版。", confirm_label="确认恢复旧版",
                    note="已经提交的审核会沿用当时选择的版本。已导出的文件仍可下载。",
                )
    pageable([{"时间": display_time(row["created_at"]), "动作": {"activate": "采用版本", "rollback": "恢复旧版"}[row["action"]],
               "所用版本": version_name(row, pair)} for row in history], "version-history",
             empty="采用首个版本后，可在这里查看切换记录。")
    if history:
        technical(history, key="version-history-details")


def rollback(service, selected, expected):
    with st.spinner("正在核对所选旧版的文件…"):
        artifact = service.rollback(selected, expected=expected)
    st.session_state["version_notice"] = (
        "已恢复旧版，版本文件核对一致。可用这个版本发起新的审核。", artifact,
    )
