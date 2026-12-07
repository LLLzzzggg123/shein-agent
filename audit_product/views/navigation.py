"""Keep the selected record with the visitor when they move between pages."""

import streamlit as st


PAGES = {
    "rules": "导入规则", "build": "发起审核", "review": "审核工作台",
    "versions": "比较与切换版本", "evaluations": "检查审核结果", "help": "怎么用 / 名词解释",
}
BUILD_BATCH = "批量审核"
REVIEW_SINGLE = "单条结果"
REVIEW_BATCH = "批量结果与导出"
STEPS = ("rules", "build", "review")


def navigate(page, **selection):
    st.session_state["workbench_page"] = PAGES[page]
    st.session_state.pop("return_from_rule", None)
    st.session_state.update(selection)
    if st.query_params:
        st.query_params.clear()


def page_button(label, page, *, key, primary=False, **selection):
    st.button(label, key=key, type="primary" if primary else "secondary",
              on_click=navigate, args=(page,), kwargs=selection)


def open_results(record_id, *, batch=False, label="查看这条审核结果"):
    selection = {"review_batch_id" if batch else "review_task_id": record_id}
    page_button(label, "review", key=f"open-results-{record_id}", primary=True,
                review_tab=REVIEW_BATCH if batch else REVIEW_SINGLE, **selection)


def refresh_guide_when_ready():
    if st.session_state.get("guide_has_result") is False:
        st.rerun()


def guide(page, *, rules_ready, result_selection, has_result):
    if page not in STEPS:
        return
    with st.container(key="o2-guide"):
        st.markdown("**三步完成验收**")
        columns = st.columns(3)
        steps = (
            ("rules", "导入规则", "已备好规则" if rules_ready else "待导入"),
            ("build", "发起审核", "已提交" if result_selection else "待提交"),
            ("review", "查看并导出结果", "可以查看" if has_result else "等待结果"),
        )
        for index, (column, (target, name, status)) in enumerate(zip(columns, steps), 1):
            with column, st.container(key=f"o2-step-{'current' if page == target else 'other'}-{target}"):
                selection = result_selection if target == "review" and page != "review" else {}
                page_button(f"{index}. {name}", target, key=f"guide-{target}", primary=page == target, **selection)
                st.caption(f"当前步骤 · {status}" if page == target else status)


def quick_help(text, key):
    with st.popover("? 速帮", type="tertiary", key=f"help-{key}"):
        st.write(text)
        page_button("打开使用帮助", "help", key=f"open-help-{key}")
