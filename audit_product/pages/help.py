"""First-run instructions and terms used during the judging walkthrough."""

from math import ceil

import streamlit as st

from audit_agent.config import ocr_model
from audit_agent.tools.key_pool import QUEUE_MESSAGE, configured_pool
from audit_product.services.live import add_slot_command, check_connection, key_setup_command, keypool_file
from audit_product.views.navigation import page_button
from audit_product.views.widgets import metrics, page_header


def show():
    page_header("怎么用 / 名词解释", "比赛评委、验收人员和现场演示者都可以按这个顺序操作。")
    show_connection_check()
    show_api_pool()
    st.subheader("第一次使用")
    st.markdown(
        "1. 核对已备好的官方规则，或导入你自己的规则文件。\n"
        "2. 发起一条审核，等页面提示可以查看结果。\n"
        "3. 打开对应结果。要交付文件时，切到「批量结果与导出」并生成下载文件。"
    )
    page_button("从导入规则开始", "rules", key="help-start", primary=True)
    st.subheader("名词解释")
    st.markdown(
        "- **规则**是评委判断商品是否符合要求的条款。\n"
        "- **审核结果**告诉你商品是否通过，或是否需要人工确认，并列出理由。\n"
        "- **判断依据**包括支撑结论的图片、页码或图上的标记。\n"
        "- **一批审核**包含同一次提交的多条规则，可以一起查看和导出。\n"
        "- **当前版本**是新审核会使用的版本。恢复旧版后，已经完成的记录照常保留。\n"
        "- **技术细节**保存了用于核对记录或排查故障的编号、文件和错误原文。"
    )
    st.subheader("常见问题")
    questions = (
        ("没有自己的规则文件，可以继续吗？",
         "可以。首次打开会备好 60 条官方规则，直接发起审核即可。"),
        ("为什么结果标着示例？",
         "此时工作台使用已保存的样例结果演示流程，没有发出正式审核请求。"),
        ("为什么图片上有时没有红框？",
         "有些结果只记录依据在哪一页。可看整页和旁边的判断依据，也可到「主办方参考」看带红框的示例。"),
        ("上传文件有几行没读进去怎么办？",
         "在「导入规则」按提示找到对应行。改好后重新上传，也可以先用已导入的规则继续。"),
        ("重开工作台后到哪里找结果和下载？",
         "打开「审核工作台」，按提交时间找到原来的审核。批量审核的下载在「批量结果与导出」。"),
    )
    for question, answer in questions:
        with st.expander(question):
            st.write(answer)


def show_connection_check():
    with st.container(key="o2-panel-live-check"):
        st.subheader("实时模式连通自检")
        st.caption("向审核模型发送一条简短消息，检查网关、密钥和模型是否可用。自检及换槽重试可能产生费用。")
        if st.button("运行连通自检", type="primary"):
            with st.spinner("正在检查审核端点…"):
                st.session_state["live_connection_check"] = check_connection()
        result = st.session_state.get("live_connection_check")
        if result is None:
            return
        reachability = {True: "可达", False: "不可达", None: "未检测"}[result.reachable]
        latency = "—" if result.latency_ms is None else f"{result.latency_ms:.0f} 毫秒"
        metrics([("审核端点", reachability, "accent"), ("审核模型", result.model, "accent"),
                 ("密钥掩码", result.key_mask, "accent"), ("单次往返耗时", latency, "accent")],
                key="connection-check")
        st.caption(f"OCR 模型配置为 {ocr_model()}。此自检使用审核端点。")
        if result.status == "ok":
            st.success(result.message)
            return
        st.warning(result.message)
        if result.status == "api_keys_invalid" or (result.status in ("missing_key", "invalid_key", "forbidden")
                                                 and configured_pool().snapshot().mode == "pool"):
            st.caption("更新下方 API 池中的槽位，重新读取配置后再运行连通自检。")
        elif result.status in ("missing_key", "invalid_key", "forbidden"):
            st.markdown("**① 在服务器终端执行下面的命令，然后粘贴有效密钥并回车。**")
            st.code(key_setup_command(), language="bash")
            st.markdown("**② 关闭当前工作台，在资料包根目录运行 `./scripts/run_live.sh` 重启。**")
            st.markdown("**③ 重开此页，再点「运行连通自检」。**")


def reload_pool():
    pool = configured_pool(reload=True)
    st.session_state.pop("live_connection_check", None)
    st.session_state["key_pool_reloaded"] = not pool.snapshot().config_error


@st.fragment(run_every=1)
def show_pool_status():
    status = configured_pool().snapshot()
    filled = sum(slot.mask is not None for slot in status.slots)
    metrics([("槽位总数", len(status.slots), "accent"), ("已填写", filled, "success"),
             ("排队请求", status.waiting, "queued")], key="key-pool")
    if status.mode == "pool":
        st.caption(f"每把密钥最多同时处理 {status.concurrency} 个请求 · 排队最多等 {status.queue_timeout:g} 秒")
    elif status.mode == "legacy":
        st.caption("当前使用单密钥模式。通过实时启动脚本进入工作台后，可在这里重读池文件。")
    else:
        st.caption("当前为演示模式。配置密钥后用 `./scripts/run_live.sh` 启动实时工作台。")
    if status.config_error:
        st.warning(status.config_error)
    if status.waiting:
        st.info(QUEUE_MESSAGE)
    st.table([
        {"槽位": f"{slot.number} 号", "密钥掩码": slot.mask or "未填写",
         "在飞数": slot.in_flight, "累计调用": slot.calls, "429 次数": slot.http_429s,
         "状态": f"冷却中 · {ceil(slot.cooldown_seconds)} 秒" if slot.cooldown_seconds else
         ("可调度" if slot.mask else "空槽位")}
        for slot in status.slots
    ], border="horizontal")


def show_api_pool():
    with st.container(key="o2-panel-api-pool"):
        st.subheader("API 池")
        st.button("重新读取配置", key="reload-key-pool", on_click=reload_pool)
        if st.session_state.pop("key_pool_reloaded", False):
            st.success("已重新读取配置。")
        show_pool_status()
        slots = configured_pool().snapshot().slots
        slot = next((slot.number for slot in slots if slot.mask is None), slots[-1].number + 1)
        with st.expander("添加密钥"):
            st.markdown(
                f"1. 打开服务器上的 `{keypool_file()}` 填写 {slot} 号槽，或在 Bash 终端用下方命令写入。\n"
                "2. 点击「重新读取配置」。\n"
                "3. 确认该槽显示密钥掩码，再运行连通自检。"
            )
            st.code(add_slot_command(slot), language="bash", wrap_lines=True)
