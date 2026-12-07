"""Model and credential configuration shared by the Agent and workbench."""

import os

DEFAULT_AUDIT_MODEL = "qwen3.7-flash"
DEFAULT_OCR_MODEL = "qwen3.5-ocr"


def api_key():
    return os.environ.get("OPENAI_API_KEY", "").strip()


def audit_model():
    return os.environ.get("O2_AUDIT_MODEL", "").strip() or DEFAULT_AUDIT_MODEL


def ocr_model():
    return os.environ.get("O2_OCR_MODEL", "").strip() or DEFAULT_OCR_MODEL
