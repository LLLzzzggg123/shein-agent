"""使用注入的对话工具将规则原文解读为可缓存的分流计划。"""

import json

from ..business_rules.rule_plan import validate_plan


class RuleInterpreter:
    def __init__(self, chat, prompt):
        self.chat = chat
        self.prompt = prompt

    def interpret(self, rule, model, uid):
        prompt = self.prompt + "\n" + json.dumps(rule, ensure_ascii=False)
        for attempt in range(2):
            reply = self.chat(prompt, model=model, uid=uid, stage="rule_analysis", json_format=True)
            try:
                return validate_plan(json.loads(reply))
            except ValueError as error:
                if attempt:
                    raise
                prompt += (f"\n上次结构校验失败（{error}）。重新独立输出完整 JSON。每项证据必须分别写"
                           " fact、source、kind，kind 只填一个允许的字面值。")
