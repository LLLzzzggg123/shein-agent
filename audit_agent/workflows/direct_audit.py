"""执行由模型给出业务结论的直接审核流程。

优先使用构建时冻结的规则解读。按需解读时通过 rule_plan_cache 跨商品复用取证和分流计划。
读取规则计划与 routing 参数，选择原图审核或逐图 OCR 后审核。
OCR 为空、调用失败、需要原图或适用规则仍有疑义时，记录原因并回到原图。
模型结论交给官方协议适配层处理，原图回复格式错误时重试一次。
修改 OCR 分流与回退条件时从这里入手。
"""

_TOOL_ERRORS = (ValueError, KeyError, TypeError, OSError, RuntimeError)


def audit_direct(run, rule, memory, routing):
    images = run.load_images()
    if routing != "image":
        plan = _rule_plan(run, rule, memory)
        if plan and images and (plan["route"] == "ocr" or
                                (plan["route"] == "conditional" and routing == "hybrid")):
            result = _audit_ocr(run, plan, images)
            if result is not None:
                return result
        elif plan and plan["route"] == "conditional" and routing == "conservative":
            run.event("routing_choice", choice="conditional_image")

    feedback = None
    agent = run.agents["audit"]
    for attempt in (1, 2):
        reply = agent.ask_image(run, images, attempt, feedback)
        try:
            return run.validate(agent.decode(run, reply))
        except ValueError as error:
            if attempt == 2:
                raise
            feedback = str(error)


def _rule_plan(run, rule, memory):
    key, policy, task = run.rule_key, run.policy, run.task
    fields = {"rule": key}
    if rule.precompiled:
        plan = rule.plan
        fields["outcome"] = "compiled" if plan else "fallback"
        if not plan:
            fields["detail"] = rule.plan_failure
    else:
        model = policy.model
        try:
            plan, hit = memory.get_or_analyze(
                rule_id=task["rule_id"], version=task["rule_version"], rule_text=rule.text,
                general=policy.general, supplement=policy.supplement, model=model,
                analyze=lambda values: run.tools.call("analyze_rule", values, model, run.uid),
                rule_prompt=policy.prompts.rule_analysis,
            )
            fields["outcome"] = "hit" if hit else "miss"
        except _TOOL_ERRORS as error:
            plan = None
            fields.update(outcome="fallback", error=type(error).__name__, detail=str(error)[:200])
    if plan:
        fields["planned_route"] = plan["route"]
    run.event("rule_memory", **fields)
    return plan


def _audit_ocr(run, plan, images):
    try:
        pages = [
            {"page": index, "role": material["role"], "source_page": material["page_index"],
             "words": run.tools.call("ocr", uri, run.uid)}
            for index, (material, uri) in enumerate(zip(run.materials, images), 1)
        ]
    except _TOOL_ERRORS as error:
        run.event("route", fallback="ocr_failed", error=type(error).__name__)
        return None
    if not all(page["words"] for page in pages):
        run.event("route", fallback="empty_ocr")
        return None

    try:
        agent = run.agents["audit"]
        reply = agent.ask_ocr(run, plan, pages)
        result = agent.decode(run, reply, allow_fallback=True)
        if result is None:
            reason = "model_needs_image"
        else:
            run.validate(result)
            if result.label == "ambiguous" and result.applicability == "applicable":
                reason = "ocr_applicable_ambiguous"
            else:
                return result
    except _TOOL_ERRORS as error:
        run.event("route", fallback="ocr_audit_failed", detail=str(error)[:200])
        return None
    run.event("route", fallback=reason)
    return None
