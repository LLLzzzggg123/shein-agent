"""Shared presentation and confirmation controls for the workbench."""

import sqlite3
from datetime import datetime, timedelta, timezone
from html import escape
from re import search
from unicodedata import east_asian_width

import pandas as pd
import streamlit as st
import streamlit_shadcn_ui as ui

from audit_agent.tools.key_pool import QUEUE_TIMEOUT_MESSAGE
from audit_agent.tools.qwen_client import POOL_ERROR_MESSAGES
from audit_product.views.navigation import quick_help
from audit_product.views.theme import TABLE_ROW_HEIGHT, TABLE_STRIPE


STATUS_BADGES = {"queued": "⚪ 等待中", "running": "🔵 正在处理", "succeeded": "🟢 已完成",
                 "failed": "🔴 未完成", "disabled": "⚪ 已停用"}
STATUSES = {key: badge.split(" ", 1)[1] for key, badge in STATUS_BADGES.items()}
MODES = {"demo": "示例审核", "live": "正式审核"}
ERRORS = (OSError, KeyError, TypeError, ValueError, sqlite3.Error)

RULE_ERRORS = {
    "invalid_utf8": "文件的文字编码无法读取。", "invalid_json": "这一行的写法与规则模板不符。",
    "invalid_fields": "缺少规则编号、版本或正文。", "invalid_rule_id": "规则编号应在 R001 到 R060 之间。",
    "invalid_version": "请使用类似 3.0 的规则版本。", "invalid_value": "这一行含无法保存的字符或数字。",
    "empty_file": "文件里没有规则。", "too_many_records": "规则超过 10 万条，请拆成多个文件。",
    "line_too_long": "这一行超过 512 KB，请缩短正文。",
}
ATTEMPT_ERRORS = {
    "rule_failed": "这条规则的内容无法读取。",
    "workbench_interrupted": "工作台关闭时，审核还没结束。",
    "result_file_failed": "审核结果未能保存到本机。",
    "build_failed": "工作台没能准备好这条规则。",
    "audit_failed": "工作台没能读到完整的审核结果。",
    "snapshot_failed": "工作台没能读取这次审核所用的文件。",
}
POOL_ATTEMPT_ERRORS = {QUEUE_TIMEOUT_MESSAGE, *POOL_ERROR_MESSAGES.values()}
COLUMN_WIDTHS = {
    "规则编号": 90, "版本": 112, "规则": 136, "行号": 76, "源页": 76, "状态": 104, "动作": 100,
    "提交时间": 182, "时间": 182, "怎么改": 360, "审核方式": 132, "所用版本": 230, "样例": 250,
    "尝试 ID": 92, "上一次尝试": 112, "恢复次数": 96, "单元 ID": 295, "审核单元 ID": 295,
    "任务 ID": 300, "规则族": 156, "源文件": 190, "标题": 248, "原因": 310, "事实": 350,
    "产物版本": 192, "审核版本": 192, "时间（UTC）": 184, "提交时间（UTC）": 184,
    "恢复时间（UTC）": 184, "SHA-256": 274, "入口": 285, "材料 ID": 140,
}


def sidebar_brand():
    st.html('<div class="o2-brand"><span class="o2-brand-mark" aria-hidden="true">O2</span>商品审核官</div>')


def badge(text, tone="accent"):
    return f'<span class="o2-badge o2-tone-{tone}">{escape(text)}</span>'


def page_header(title, description, status=None, tone="accent", *, help_text=None):
    with st.container(key="o2-page-header"):
        content, flag = st.columns([4, 1], vertical_alignment="center")
        with content:
            st.title(title, anchor=False)
            st.caption(description)
        with flag:
            if status:
                st.html(f'<div class="o2-header-badge">{badge(status, tone)}</div>')
            if help_text:
                quick_help(help_text, title)


def _notice(style, icon, body):
    st.html(f'<div class="o2-{style}"><span class="o2-icon" aria-hidden="true">{icon}</span><div>{body}</div></div>')


def demo_notice(text):
    _notice("demo", "science", f"<strong>以下为示例数据，仅用于演示流程。</strong>{escape(text)}")


def empty_state(text, *, icon="inbox"):
    _notice("empty", icon, escape(text))


def technical(data=None, *, key=None):
    details = st.expander("技术细节", key=key)
    if data is not None:
        with details:
            if isinstance(data, str):
                st.code(data, language=None, wrap_lines=True)
            else:
                st.json(data)
    return details


def recover(title, reason, actions, *, raw=None, key=None):
    st.error(f"**{title}** {reason}")
    st.markdown("\n".join(f"{index}. {action}" for index, action in enumerate(actions, 1)))
    if raw is not None:
        technical(raw if isinstance(raw, (dict, list)) else str(raw), key=key)


def valid_rule_file(file):
    if file.name.lower().endswith(".jsonl") and file.size <= 64 * 1024 * 1024:
        return True
    recover("这个规则文件未能使用。", "文件后缀与规则模板不同，或文件大于 64 MB。",
            ("核对使用的是规则模板对应的文件。", "文件过大时，请拆成几份。", "移除该文件后，可先用官方规则继续。"),
            raw="规则文件须为 JSONL，大小不超过 64 MB。")
    return False


def attempt_reason(code):
    if code in POOL_ATTEMPT_ERRORS:
        return code
    return ATTEMPT_ERRORS.get(code, "审核未得到可用结果。")


def attempt_recovery(record, result, *, key=None):
    rule_error = record["error_code"] == "rule_failed"
    if record["error_code"] in POOL_ATTEMPT_ERRORS:
        steps = ("到「怎么用 / 名词解释」查看 API 池。", "等有可用槽位后，再用原规则试一次。")
    elif rule_error:
        steps = ("检查规则编号、版本和正文。", "改好规则文件后重新提交一批。")
    else:
        steps = ("核对原规则和材料是否可用。", "用原规则再试一次。")
    recover(
        "这条审核没完成。", attempt_reason(record["error_code"]),
        (*steps, "仍然失败时，把技术细节交给现场支持。"),
        raw={"错误码": record["error_code"], "原始原因": result.get("error"),
             "尝试 ID": record["attempt_id"]}, key=key,
    )


def display_time(value):
    if not value:
        return "时间未记录"
    timestamp = datetime.fromisoformat(value)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(timezone(timedelta(hours=8))).strftime("%m月%d日 %H:%M:%S")


def record_label(record, number, name):
    return f"{name} {number} · {display_time(record['created_at'])}"


def rule_label(rule_id, version, title=""):
    return f"{rule_id}（{version} 版）" + (f" {title}" if title else "")


def remaining_time(rows, waiting):
    durations = [(datetime.fromisoformat(row["finished_at"]) -
                  datetime.fromisoformat(row["started_at"])).total_seconds()
                 for row in rows if row.get("finished_at") and row.get("started_at")]
    if not durations:
        return "完成首条后可估算剩余时间。"
    seconds = max(1, sum(durations) / len(durations)) * waiting
    if seconds < 60:
        return "预计还需不到 1 分钟。"
    minutes = round(seconds / 60)
    return f"预计还需 {max(1, minutes - 1)} 至 {minutes + 1} 分钟。"


def metric_card(label, value, *, key, tone="accent"):
    with st.container(key=f"o2-metric-{tone}-{key}"):
        ui.metric_card(label, value, key=key, variant="dashboard")


def metrics(items, *, key):
    with st.container(key=f"o2-metrics-{key}"):
        for i, (column, (label, value, tone)) in enumerate(zip(st.columns(len(items)), items)):
            with column:
                metric_card(label, value, key=f"{key}-{i}", tone=tone)


def completion_ring(done, total):
    percent = round(done * 100 / total) if total else 0
    st.html(f'<div class="o2-ring-summary">'
            f'<div class="o2-ring" style="--o2-ring-value:{percent}%" aria-hidden="true"><span>{percent}%</span></div>'
            f'<span role="progressbar" aria-label="批次完成进度" aria-valuenow="{percent}" '
            f'aria-valuemin="0" aria-valuemax="100">已处理 {done} / {total} 条</span></div>')


def reason_text(text):
    st.html(f'<div class="o2-reason">{escape(text)}</div>')


def pageable(rows, key, *, size=15, empty="没有符合条件的记录。可调整筛选条件后再查看。"):
    if not rows:
        empty_state(empty)
        return
    pages = (len(rows) + size - 1) // size
    page = st.selectbox("页码", range(1, pages + 1), key=f"{key}-{pages}") if pages > 1 else 1
    st.caption(f"共 {len(rows)} 条 · 第 {page}/{pages} 页")
    start = (page - 1) * size
    current = rows[start:start + size]
    frame = pd.DataFrame(current)
    striped = frame.style.set_uuid("o2").set_properties(subset=pd.IndexSlice[frame.index[1::2], :],
                                         **{"background-color": TABLE_STRIPE})
    st.dataframe(striped, hide_index=True, width="stretch", row_height=TABLE_ROW_HEIGHT,
                 column_config={name: st.column_config.Column(width=COLUMN_WIDTHS.get(name, 160))
                                for name in frame.columns},
                 key=f"table-{key}")

    # Keep the full value in the grid for sorting and copying. Offer a wrapped
    # reading view for text that could overflow the column at its default width.
    fields = [(f"第 {start + i + 1} 条 · {name}", value)
              for i, row in enumerate(current) for name, value in row.items()
              if isinstance(value, str) and
              ("\n" in value or _text_width(value) * 8 + 24 > COLUMN_WIDTHS.get(name, 160))]
    if fields:
        reader = st.expander("查看完整文本", icon=":material/notes:", key=f"table-full-{key}", on_change="rerun")
        if reader.open:
            with reader:
                selected = st.selectbox("选择记录和字段", range(len(fields)), key=f"table-text-{key}-{page}",
                                        format_func=lambda index: fields[index][0])
                st.html(f'<pre class="o2-table-detail">{escape(fields[selected][1])}</pre>')


def _text_width(value):
    # CJK characters generally take two Latin character cells.
    return sum(2 if east_asian_width(char) in ("W", "F") else 1 for char in value)


def remember_batch(batch_id):
    st.session_state["last_batch"] = batch_id
    st.session_state["build_batch_id"] = batch_id
    st.session_state["review_batch_id"] = batch_id


def confirm_action(title, message, submit, *, key, target, confirm_label, note=None):
    @st.dialog(title)
    def dialog():
        st.write(message)
        if note:
            st.caption(note)
        accept, cancel = st.columns(2)
        with accept:
            confirmed = st.button(confirm_label, type="primary", key=key, width="stretch")
        with cancel:
            if st.button("取消", key=f"{key}-cancel", width="stretch"):
                st.rerun()
        if confirmed:
            try:
                submit()
            except ERRORS as error:
                line = search(r"验收规则第 (\d+) 行无法指派", str(error))
                if line:
                    reason = f"第 {line[1]} 行的编号或版本无法和所选规则对应，也可能已在前面出现。"
                    actions = ("检查这一行的编号和版本。", "删掉重复行，再选修正过的文件。", "也可先移除文件，用官方规则继续。")
                else:
                    reason = "所选记录无法使用，或刚被其他人更改。"
                    actions = ("取消并查看当前选择。", "重新选好记录后再试。", "仍然失败时，把技术细节交给现场支持。")
                recover(target, reason, actions, raw=error)
            else:
                st.rerun()

    dialog()


def confirm_calls(count, submit, *, key, target):
    confirm_action(
        "确认提交正式审核",
        f"预计发起 {count} 次模型调用。实际次数取决于可审核样例和规则，可能产生费用。",
        lambda: remember_batch(submit(count)),
        key=key, target=target, confirm_label="确认并提交",
        note="API 池换槽重试会增加请求次数。工作台意外关闭后，未完成的审核也可能再次发出请求。",
    )
