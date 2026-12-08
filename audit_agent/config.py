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
    return nested if (nested / "02_协议与评分" / "校验工具").is_dir() else ROOT


def protocol_directory():
    configured = os.environ.get("O2_PROTOCOL_DIR")
    if configured:
        return Path(configured).expanduser()
    return pack_root() / "02_协议与评分" / "校验工具"


def load_env_file(path):
    """从仓库的 .env 读取配置，优先使用运行环境已有的值。"""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, separator, value = line.partition("=")
        key = key.strip()
        if not separator or not key or key in os.environ:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        os.environ[key] = value


def api_key():
    return os.environ.get("OPENAI_API_KEY", "").strip()


def audit_model():
    return os.environ.get("O2_AUDIT_MODEL", "").strip() or DEFAULT_AUDIT_MODEL


def ocr_model():
    return os.environ.get("O2_OCR_MODEL", "").strip() or DEFAULT_OCR_MODEL
