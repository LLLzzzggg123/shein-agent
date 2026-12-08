"""Model, credential and official-pack path configuration."""

import os
from pathlib import Path

DEFAULT_AUDIT_MODEL = "qwen3.7-flash"
DEFAULT_OCR_MODEL = "qwen3.5-ocr"
ROOT = Path(__file__).resolve().parent.parent


def pack_root():
    """Resolve the official pack, preferring O2_PACK and the nested local layout."""
    configured = os.environ.get("O2_PACK")
    if configured:
        return Path(configured).expanduser()
    nested = ROOT / "O2_AI商品审核官_资料包"
    return nested if nested.is_dir() else ROOT


def protocol_directory():
    configured = os.environ.get("O2_PROTOCOL_DIR")
    if configured:
        return Path(configured).expanduser()
    return pack_root() / "02_协议与评分" / "校验工具"


def api_key():
    return os.environ.get("OPENAI_API_KEY", "").strip()


def audit_model():
    return os.environ.get("O2_AUDIT_MODEL", "").strip() or DEFAULT_AUDIT_MODEL


def ocr_model():
    return os.environ.get("O2_OCR_MODEL", "").strip() or DEFAULT_OCR_MODEL
