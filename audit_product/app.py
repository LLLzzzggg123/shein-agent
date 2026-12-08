"""Streamlit entry point for the local workbench."""

import os
import sys
from pathlib import Path

import streamlit as st

# The Streamlit console script starts with only the app directory on its import path.
workspace = str(Path(__file__).resolve().parents[1])
if workspace not in sys.path:
    sys.path.insert(0, workspace)

from audit_agent.config import audit_model, load_env_file

# Load paths before the service modules resolve the official pack.
load_env_file(Path(workspace) / ".env")

from audit_agent.tools.key_pool import configured_pool
from audit_product.jobs.executor import BatchExecutor
from audit_product.pages import build, evaluations, help, review, rules, versions
from audit_product.services.batches import BatchService
from audit_product.services.evaluations import EvaluationService
from audit_product.services.persistence import PersistenceService
from audit_product.services.review import ReviewService
from audit_product.services.rules import WORKSPACE, RuleService
from audit_product.services.runs import RunService
from audit_product.services.versions import VersionService
from audit_product.views.navigation import PAGES, REVIEW_BATCH, REVIEW_SINGLE, STEPS, guide
from audit_product.views.theme import apply_theme
from audit_product.views.widgets import ERRORS, badge, display_time, recover, sidebar_brand, technical


@st.cache_resource(show_spinner=False)
def open_workbench(db):
    runs = RunService(db)
    runs.initialize()
    rules_service = RuleService(db)
    rules_service.import_official()
    batches = BatchService(runs)
    persistence = PersistenceService(db)
    persistence.start()
    executor = BatchExecutor(batches).start()
    return rules_service, runs, batches, persistence, executor


def show_workbench():
    apply_theme()
    with st.sidebar:
        sidebar_brand()
        if configured_pool().available():
            st.html(badge(f"实时模式·模型 {audit_model()}", "running"))
        else:
            st.html(badge("演示模式", "warning"))
        names = tuple(PAGES.values())
        initial_page = PAGES.get(st.query_params.get("page"), PAGES["rules"])
        page = st.radio("前往页面", names, index=names.index(initial_page), key="workbench_page")

    db = Path(os.environ.get("O2_PRODUCT_DB", WORKSPACE / "var" / "product" / "product.sqlite")).resolve()
    try:
        with st.spinner("正在打开工作台并检查已保存的规则…"):
            rules_service, runs, batches, persistence, _ = open_workbench(db)
    except ERRORS as error:
        recover("工作台暂时无法打开。", "工作台没能读取本地的规则或记录。",
                ("刷新页面试一次。", "请现场工作人员检查存储位置和权限。",
                 "交给现场支持时，请附上技术细节。"), raw=error)
        return
    show_restart_check(persistence)

    route = next(key for key, value in PAGES.items() if value == page)
    try:
        if route in STEPS:
            show_guide(route, rules_service, runs, batches)
        show_page(route, rules_service, runs, batches)
    except ERRORS as error:
        recover("此页暂时打不开。", "工作台没能读取或核对本页所需的记录。",
                ("刷新后再试一次。", "可从侧栏先去其他页面。", "交给现场支持时，请附上技术细节。"), raw=error)


def show_guide(route, rules_service, runs, batches):
    single_runs = runs.list_runs()
    many_runs = batches.list_batches()
    has_result = any(row["status"] in ("succeeded", "failed") for row in single_runs)
    if not has_result:
        has_result = any(
            row["status"] in ("succeeded", "failed")
            for batch in many_runs for row in batches.snapshot(batch["batch_id"])
        )
    selection = {}
    if many_runs and (not single_runs or many_runs[0]["created_at"] > single_runs[0]["created_at"]):
        selection = {"review_tab": REVIEW_BATCH, "review_batch_id": many_runs[0]["batch_id"]}
    elif single_runs:
        selection = {"review_tab": REVIEW_SINGLE, "review_task_id": single_runs[0]["batch_id"]}
    st.session_state["guide_has_result"] = has_result
    guide(route, rules_ready=bool(rules_service.list_imports()), result_selection=selection, has_result=has_result)


def show_page(route, rules_service, runs, batches):
    if route == "rules":
        rules.show(rules_service)
    elif route == "build":
        build.show(runs, batches)
    elif route == "review":
        review.show(runs, ReviewService(batches))
    elif route == "versions":
        versions.show(VersionService(batches))
    elif route == "evaluations":
        evaluations.show(EvaluationService(batches))
    else:
        help.show()


def show_restart_check(persistence):
    with st.sidebar.expander("检查重启记录"):
        try:
            if st.button("保存重启前记录"):
                persistence.save_checkpoint()
                st.success("已保存。重开工作台后，在这里查看是否保留。")
            state, rows = persistence.status()
            st.caption(f"已启动 {state['startup_count']} 次")
            if previous := state.get("previous_start"):
                st.caption(f"上次启动于 {display_time(previous)}")
            if rows:
                saved = state["checkpoint"]["startup_count"]
                st.caption(f"记录保存于第 {saved} 次启动。")
                for row in rows:
                    label = {"一致": "仍在", "待创建": "保存时还没有", "未找到": "未找到"}[row["状态"]]
                    st.caption(f"{row['对象']} · {label}")
            else:
                st.caption("完成审核并保存记录，重开后可对照检查。")
            technical({"SQLite schema": persistence.schema(), "启动记录": state, "记录对照": rows},
                      key="restart-details")
        except ERRORS as error:
            recover("无法核对重启记录。", "工作台没能读取这份本地记录。",
                    ("重新打开检查。", "完成一条审核后重新保存。", "仍然失败时，联系现场支持。"),
                    raw=error)


def main():
    st.set_option("client.toolbarMode", "minimal")
    st.set_option("client.showErrorDetails", "none")
    st.set_page_config(page_title="O2 商品审核官", layout="wide")
    st.navigation([st.Page(show_workbench, title="工作台", default=True)], position="hidden").run()


if __name__ == "__main__":
    main()
