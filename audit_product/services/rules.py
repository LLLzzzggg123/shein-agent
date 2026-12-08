"""Import rule JSONL and expose its catalogue and diagnostics."""

import json
import re
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from audit_agent.config import pack_root, protocol_directory
from audit_agent.contracts.official_protocol import load_official_tool

from audit_product.storage import ProductStore, open_database


WORKSPACE = Path(__file__).resolve().parents[2]
PACK = pack_root()
OFFICIAL_RULES = PACK / "01_规则包" / "进阶规则60条.jsonl"
BASE_RULES = OFFICIAL_RULES.with_name("基础规则版本.jsonl")


class RuleService:
    def __init__(self, db):
        self.db = db
        self.root = db.parent
        self.contracts = load_official_tool(protocol_directory(), "contracts")

    def import_official(self):
        return self.import_bytes(OFFICIAL_RULES.name, self.contracts.regular_bytes(OFFICIAL_RULES))

    def import_bytes(self, source_name, data):
        if len(data) > self.contracts.MAX_FILE_BYTES:
            raise ValueError("规则文件超过 64 MB")
        digest = sha256(data).hexdigest()
        import_id = f"rules-{digest}"
        with open_database(self.db) as connection:
            store = ProductStore(connection)
            if store.get_import(import_id):
                return self._outcome(store, import_id, None)

        rules, bad = self._parse(data)
        relative = Path("imports") / import_id / "rules.jsonl"
        snapshot = self.root / relative
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=snapshot.parent, delete=False) as stream:
            staged = Path(stream.name)
            try:
                stream.write(data)
                stream.close()
                staged.replace(snapshot)
            finally:
                staged.unlink(missing_ok=True)

        name = Path(source_name.replace("\\", "/")).name[:256] or "rules.jsonl"
        with open_database(self.db) as connection:
            store = ProductStore(connection)
            counts = store.import_rules(import_id, relative.as_posix(), digest, name, rules, bad)
            return self._outcome(store, import_id, counts)

    def _outcome(self, store, import_id, counts):
        added, duplicates = counts if counts is not None else (0, 0)
        return {
            "import_id": import_id, "reused": counts is None, "added": added, "duplicates": duplicates,
            "bad_count": len(store.list_bad_rules(import_id)),
        }

    def _parse(self, data):
        rules, bad = [], []
        for line_no, raw in enumerate(data.split(b"\n"), 1):
            if not raw.strip():
                continue
            if len(rules) + len(bad) == self.contracts.MAX_RECORDS:
                bad.append((line_no, "too_many_records", "超出 100,000 行的导入上限"))
                break
            if len(raw) > self.contracts.MAX_LINE_BYTES:
                bad.append((line_no, "line_too_long", "单行超过 512 KB"))
                continue
            try:
                line = raw.decode("utf-8")
                row = self.contracts.strict_loads(line)
            except UnicodeDecodeError:
                bad.append((line_no, "invalid_utf8", "该行须使用 UTF-8 编码"))
                continue
            except ValueError as error:
                detail = str(error)[:200].encode("utf-8", errors="replace").decode("utf-8")
                bad.append((line_no, "invalid_json", f"JSON 格式错误（{detail}）"))
                continue
            if not isinstance(row, dict) or any(
                not self.contracts.nonempty(row.get(field))
                for field in ("rule_id", "version", "rule_text")
            ):
                bad.append((line_no, "invalid_fields", "须包含非空 rule_id、version 和 rule_text"))
                continue
            rule_id, version = row["rule_id"], row["version"]
            if not re.fullmatch(r"R(?:00[1-9]|0[1-5][0-9]|060)", rule_id):
                bad.append((line_no, "invalid_rule_id", "进阶规则编号须在 R001–R060 内"))
                continue
            if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,2}", version) or len(version) > 32:
                bad.append((line_no, "invalid_version", "版本须为点分数字，例如 3.0"))
                continue
            try:
                json.dumps(row, ensure_ascii=False, allow_nan=False).encode("utf-8")
            except (ValueError, UnicodeError, RecursionError):
                bad.append((line_no, "invalid_value", "规则包含无法保存的 Unicode 或数字"))
                continue
            rules.append((line_no, rule_id, version, sha256(row["rule_text"].encode("utf-8")).hexdigest()))
        if not rules and not bad:
            bad.append((1, "empty_file", "文件没有规则记录"))
        return rules, bad

    def list_rules(self):
        with open_database(self.db) as connection:
            store = ProductStore(connection)
            rules = [dict(row) for row in store.list_rules()]
            imports = {row["source_path"]: row for row in store.list_imports()}

        snapshots = {}
        for rule in rules:
            source = rule["source_path"]
            imported = imports.get(source)
            if source not in snapshots:
                path = self.root / source
                snapshots[source] = []
                try:
                    if imported and path.resolve().is_relative_to(self.root):
                        data = self.contracts.regular_bytes(path)
                        if sha256(data).hexdigest() == imported["source_sha256"]:
                            snapshots[source] = data.split(b"\n")
                except (OSError, ValueError):
                    pass
            rule["source_name"] = (imported["source_name"] if imported else None) or source
            lines = snapshots[source]
            if not lines:
                continue
            try:
                line = lines[rule["source_line"] - 1].decode("utf-8")
                original = self.contracts.strict_loads(line)
                if sha256(original["rule_text"].encode("utf-8")).hexdigest() == rule["content_sha256"]:
                    for key in ("title", "rule_family", "rule_text"):
                        if isinstance(original.get(key), str):
                            rule[key] = original[key]
            except (IndexError, KeyError, TypeError, ValueError):
                pass
        return rules

    def list_imports(self):
        with open_database(self.db) as connection:
            return [dict(row) for row in ProductStore(connection).list_imports()]

    def list_base_rules(self):
        return [row | {"source_name": BASE_RULES.name, "source_line": index, "rule_version": row["version"]}
                for index, row in enumerate(self.contracts.read_rows(BASE_RULES, False), 1)]

    def list_bad_rules(self, import_id):
        with open_database(self.db) as connection:
            return [dict(row) for row in ProductStore(connection).list_bad_rules(import_id)]
