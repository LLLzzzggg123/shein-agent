"""Present the result first and keep exact records available for verification."""

import streamlit as st

from audit_product.services.batches import total_model_usage
from audit_product.views.audit_copy import verdict_reason
from audit_product.views.widgets import attempt_recovery, demo_notice, metrics, reason_text, rule_label, technical


LABELS = {"pass": "通过", "reject": "不通过", "ambiguous": "待人工确认", None: "暂无结论"}
APPLICABILITY = {"applicable": "适用", "not_applicable": "不适用", "unknown": "无法确定", None: "暂无结论"}
VERDICT_TONES = {"pass": "success", "reject": "failure", "ambiguous": "warning"}


def show_build(build, *, key="build-output-details"):
    st.caption(f"已准备审核所用的 {build['rules']} 条规则。")
    technical({"准备记录": build}, key=key)


def show_verdict(audit, *, key):
    label = audit["label"]
    metrics([("审核结论", LABELS[label], VERDICT_TONES.get(label, "queued")),
             ("这条规则是否适用", APPLICABILITY[audit["applicability"]], "accent")], key=key)
    reason_text(verdict_reason(audit["reason"]))


def show_result(task, result):
    st.subheader(rule_label(task["rule_id"], task["rule_version"]))
    if task["workbench_mode"] == "demo":
        demo_notice("结论和用量来自同一个公开样例，本次没有正式审核请求。")
    if task["status"] == "failed":
        attempt_recovery(task, result, key="result-error")
    if task["status"] == "queued":
        st.info("这条审核已提交，正在等待开始。")
    elif task["status"] == "running":
        st.progress(0, text="正在审核这条规则。完成后会在此处显示结论。")
    if (audit := result.get("audit")) and audit["execution_status"] != "error":
        show_verdict(audit, key="audit-verdict")


def show_result_details(task, result, *, batch=None, digest=None):
    audit = result.get("audit")
    mode = task["workbench_mode"]
    if mode == "live":
        show_model_usage(mode, key="audit-usage", usage=total_model_usage([result.get("usage")]))
    elif audit:
        usage = result["usage"]
        st.subheader("审核用时与请求次数")
        st.caption("演示数据，无真实调用。")
        metrics([
            ("示例审核用时", f"{audit['latency_ms'] / 1000:.2f} 秒", "accent"),
            ("示例千问请求", usage["calls"], "accent"),
        ], key="audit-usage")
    raw = {"任务 ID": task.get("batch_id"), "审核样例 ID": task["unit_key"], "尝试 ID": task["attempt_id"],
           "审核文件 SHA-256": digest, "结果": result}
    if batch and batch["artifact_id"]:
        raw.update({"所用版本 ID": batch["artifact_id"], "所用版本": batch["artifact_version"],
                    "所用版本 SHA-256": batch["artifact_sha256"]})
    technical(raw, key="audit-output-details")


def show_model_usage(mode, *, key, usage=None, batch=False):
    if mode == "demo":
        st.caption("演示数据，无真实调用。")
        return
    st.subheader("本批次模型用量" if batch else "本次模型用量")
    latency, tokens = usage["latency_ms"], usage["tokens"]
    metrics([("调用次数", usage["calls"], "accent"),
             ("调用总耗时", f"{latency / 1000:.2f} 秒" if latency is not None else "未完整记录", "accent"),
             ("Token 用量", f"{tokens:,}" if tokens is not None else "未完整记录", "accent")], key=key)
