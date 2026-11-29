"""实现官方总则允许的文字、型号和日期转换。

normalize_text 使用 Unicode NFKC 并清理首尾空白。
normalize_model 在此基础上额外处理拉丁字母大小写、半角空格和连字符。
parse_date 核对 YYYY-MM-DD 形式及真实公历日期，无法解析时返回 None。
B001 和进阶规则共用这里的函数。单条规则的例外放在对应规则函数中。
"""

import re
import string
import unicodedata
from datetime import date


_MODEL_TRANSLATION = str.maketrans(string.ascii_uppercase, string.ascii_lowercase, " -")


def normalize_text(value):
    return unicodedata.normalize("NFKC", value).strip()


def normalize_model(value):
    return normalize_text(value).translate(_MODEL_TRANSLATION)


def parse_date(value):
    value = normalize_text(value)
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return None
