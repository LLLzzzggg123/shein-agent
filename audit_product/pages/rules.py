"""Import rules and help visitors fix unreadable lines."""

import streamlit as st

from audit_product.views.navigation import page_button
from audit_product.views.widgets import (
    ERRORS, RULE_ERRORS, display_time, empty_state, page_header, pageable, recover, rule_label, technical, valid_rule_file,
)


def show(service):
    rules = service.list_rules()
    page_header("导入规则", "使用比赛官方规则，也可以添加自己的规则文件。",
                f"已备好 {len(rules)} 条规则" if rules else "还没有规则",
                help_text="第一次使用时，官方规则会自动备好。只想看看怎么审核，可以直接点「去发起审核」。")
    if rules:
        st.write("规则已备好，可以发起审核。")
        page_button("去发起审核", "build", key="rules-next", primary=True)
    else:
        empty_state("还没有导入规则，先导入官方规则或选择自己的规则文件。")

    focus = bool(st.session_state.get("requested_rule") or st.session_state.get("return_from_rule") or (
        st.query_params.get("rule_id") and st.query_params.get("rule_version")
    ))
    if focus:
        show_originals(service, rules)
    official, upload = st.columns([1, 1.55])
    outcome = None
    try:
        with official, st.container(key="o2-panel-official"):
            st.subheader("使用官方规则")
            st.caption("重复导入时，已有规则会保留。")
            if st.button("导入官方规则", type="primary" if not rules else "secondary"):
                with st.spinner("正在读取官方规则…"):
                    outcome = service.import_official()
        with upload, st.form("rule-upload"):
            st.subheader("添加自己的规则")
            file = st.file_uploader("选择规则文件")
            if st.form_submit_button("导入文件"):
                if file is None:
                    recover("还没导入文件。", "请先选择一个规则文件。",
                            ("从电脑上选择规则文件。", "选好后点击「导入文件」。", "也可以用官方规则继续。"))
                elif valid_rule_file(file):
                    with st.spinner("正在逐行检查规则文件…"):
                        outcome = service.import_bytes(file.name, file.getvalue())
    except ERRORS as error:
        recover("规则文件没能导入。", "工作台无法读取或保存这个文件。",
                ("检查文件是否能在本机打开。", "检查文件是否超过 64 MB，再选一次。",
                 "也可以先导入官方规则。"), raw=error)
    with technical(key="rules-template"):
        st.caption("上传不超过 64 MB 的 UTF-8 编码 JSONL 文件。每行一条规则，下面是一行示例。")
        st.code('{"rule_id":"R001","version":"3.0","rule_text":"填写规则正文"}', language="json")

    if outcome:
        st.session_state["rule_import"] = outcome["import_id"]
        if outcome["reused"]:
            st.success("这份文件已经读过，新增 0 条规则。可继续审核已导入的规则。")
        else:
            summary = f"已新增 {outcome['added']} 条规则，{outcome['duplicates']} 条相同规则已保留。"
            if outcome["bad_count"]:
                if outcome["added"] or outcome["duplicates"]:
                    st.info(summary)
            else:
                st.success(summary)
        if not rules and outcome["added"]:
            page_button("去发起审核", "build", key="rules-after-import", primary=True)
        rules = service.list_rules()
    show_imports(service)

    st.subheader(f"规则清单 · {len(rules)} 条")
    pageable([{"规则编号": row["rule_id"], "版本": row["rule_version"], "标题": row.get("title", "")}
              for row in rules], "rules", empty="导入规则后可在这里查看。")
    if not focus:
        show_originals(service, rules)


def show_originals(service, rules):
    originals = [*rules, *service.list_base_rules()]
    direct = st.session_state.pop("requested_rule", None)
    requested = direct or (
        st.query_params.get("rule_id"), st.query_params.get("rule_version")
    )
    target = next((index for index, row in enumerate(originals)
                   if (row["rule_id"], row["rule_version"]) == requested), None)
    # Apply the same deep link only once so the visitor can browse other rules.
    if direct or (all(requested) and st.session_state.get("opened_rule") != requested):
        st.session_state["original_rule"] = target
        st.session_state["opened_rule"] = requested
    if not all(requested):
        st.session_state.pop("opened_rule", None)
    if prior := st.session_state.pop("requested_back", None):
        st.session_state["return_from_rule"] = prior
    if back := st.session_state.get("return_from_rule"):
        page_button("返回刚才查看的结果", "review", key="return-to-review", **back)
    with st.expander("查看规则原文", expanded=all(requested) or st.session_state.get("original_rule") is not None):
        if all(requested) and target is None:
            recover("没找到这条规则的原文。", "这条规则可能还没有导入。",
                    ("选择清单中已有的规则。", "导入包含这条规则的文件。", "从审核结果重新打开原文。"))
        selected = st.selectbox(
            "选择规则", range(len(originals)), index=None, key="original_rule",
            format_func=lambda index: rule_label(originals[index]["rule_id"], originals[index]["rule_version"],
                                                 originals[index].get("title", "")),
        )
        if selected is not None:
            row = originals[selected]
            if row.get("rule_text"):
                st.code(row["rule_text"], language=None, wrap_lines=True)
            else:
                recover("规则原文无法打开。", "已保存的规则文件可能无法读取。",
                        ("选择另一条规则。", "核对当时导入的文件。", "请现场支持查看技术细节。"))
            technical({"文件名": row["source_name"], "源路径": row.get("source_path"),
                       "原始行号": row["source_line"], "摘要": row.get("content_sha256")}, key="original-details")


def show_imports(service):
    st.subheader("导入记录")
    imports = {row["import_id"]: row for row in service.list_imports()}
    if not imports:
        empty_state("导入一份规则文件后可在这里查看记录。")
        return
    selected = st.selectbox(
        "选一份导入记录", list(imports), key="rule_import",
        format_func=lambda key: f"{imports[key]['source_name'] or '规则文件'} · "
                                f"{display_time(imports[key]['created_at'])}",
    )
    bad = service.list_bad_rules(selected)
    if bad:
        recover(f"有 {len(bad)} 行没有导入。", "这些行的格式、编号或正文需要检查。",
                ("按表中的行号打开原文件。", "照提示改好后重新上传。", "也可以先用已导入的规则发起审核。"))
        pageable([{"行号": row["source_line"], "怎么改": RULE_ERRORS.get(row["error_code"], "请对照规则模板检查。")}
                  for row in bad], f"bad-rules-{selected}")
    else:
        st.caption("这份文件中的规则均已读入。")
    technical({"导入 ID": selected, "记录": imports[selected], "未读入的行": bad}, key="import-details")
