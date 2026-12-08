"""Register immutable artifacts and use the official scorer for version comparisons."""

import fcntl
from hashlib import sha256
from pathlib import Path
from shutil import copytree, rmtree
from tempfile import TemporaryDirectory
from uuid import uuid4

from audit_agent.cli import make_tools
from audit_agent.config import protocol_directory
from audit_agent.contracts.official_protocol import write_json, write_rows
from audit_agent.evaluation.runner import run_plugin
from audit_agent.io.rule_artifacts import read_artifact
from audit_agent.plugins.base import PluginSpec
from audit_agent.workflows.build import BuildWorkflow

from audit_product.services.batches import PUBLIC_GOLD, rule_key
from audit_product.services.rules import OFFICIAL_RULES
from audit_product.services.runs import BUILD_CONFIG, DEMO_DIR, SAMPLE_INPUT
from audit_product.services.snapshots import atomic_json, local_path
from audit_product.storage import ProductStore, open_database


COMPARATOR = PluginSpec("version_comparison", "audit_product.services.versions:compare")
SET_NAMES = ("repair", "protected")


def compare(inputs, outputs, references, context):
    """Runs in the Agent's isolated evaluation process with the official tools."""
    from quality import gate, metric

    def changes(old, new):
        before, after = set(old["correct_ids"]), set(new["correct_ids"])
        return {"new_errors": sorted(before - after), "fixed": sorted(after - before),
                "unchanged": sorted(set(old["outcomes"]) - (before ^ after)),
                "baseline_accuracy": old["accuracy"], "candidate_accuracy": new["accuracy"]}

    if "protected" not in inputs:
        tasks = inputs["repair"]
        refs = references["repair"]
        metrics = [metric(refs, outputs[f"{side}_repair"], tasks) for side in ("baseline", "candidate")]
        return COMPARATOR.report({"repair": changes(*metrics)})
    scored = gate(references["repair"], inputs["repair"], references["protected"], inputs["protected"],
                  outputs["predictions"], outputs["versions"])
    metrics = {name: changes(group["baseline"], group["candidate"]) for name, group in scored["sets"].items()}
    metrics.update({attr: scored[attr] for attr in ("promotion_eligible", "comparison_inputs_valid",
                                                   "new_execution_failure_ids")})
    return COMPARATOR.report(metrics)


class VersionService:
    def __init__(self, batches):
        self.batches = batches
        self.db, self.root = batches.db, batches.root
        self.contracts, self.path_digest = batches.contracts, batches.path_digest

    def active(self):
        with open_database(self.db) as connection:
            row = ProductStore(connection).get_pointer("active")
        return dict(row) if row else None

    def history(self):
        with open_database(self.db) as connection:
            return [dict(row) for row in ProductStore(connection).version_history("active")]

    def artifact(self, artifact_id):
        with open_database(self.db) as connection:
            row = ProductStore(connection).get_artifact(artifact_id)
        if row is None:
            raise ValueError(f"找不到产物 {artifact_id}，请先登记。")
        return dict(row)

    def verify(self, artifact_id):
        artifact = self.artifact(artifact_id)
        directory = local_path(self.root, artifact["directory"])
        if self.path_digest(directory) != artifact["sha256"]:
            raise ValueError(f"{artifact_id} 目录哈希不匹配，请恢复已登记的冻结产物。")
        policy = read_artifact(directory, self.contracts, self.path_digest)
        if policy["artifact_version"] != artifact["artifact_version"]:
            raise ValueError(f"{artifact_id} 产物版本不匹配，请恢复已登记的冻结产物。")
        return artifact, policy

    def _register_directory(self, directory, artifact_id, *, parent_id=None, known_hash=None):
        digest = self.path_digest(directory)
        if known_hash is not None and known_hash != digest:
            raise ValueError("源目录和复制后的产物哈希不同，请重新登记")
        policy = read_artifact(directory, self.contracts, self.path_digest)
        with open_database(self.db) as connection:
            ProductStore(connection).register_artifact(artifact_id, policy["artifact_version"],
                                                       directory.relative_to(self.root).as_posix(), digest,
                                                       parent_artifact_id=parent_id)
        return self.artifact(artifact_id)

    def register(self, source, *, parent_id=None):
        if not str(source).strip():
            raise ValueError("请填写产物目录")
        source = Path(source).expanduser().absolute()
        if not source.is_dir() or source.is_symlink():
            raise ValueError("请选择本机可读取的产物目录")
        digest = self.path_digest(source)
        if parent_id:
            if parent_id.startswith("demo-"):
                raise ValueError("正式候选请关联正式基线")
            self.verify(parent_id)
        artifact_id = f"version-{uuid4().hex}"
        path = self.root / "artifacts" / artifact_id
        try:
            copytree(source, path, symlinks=True)
            return self._register_directory(path, artifact_id, parent_id=parent_id, known_hash=digest)
        except Exception:
            if path.exists():
                rmtree(path)
            raise

    def demo_pair(self):
        path = self.root / "versions" / "demo.json"
        return self.contracts.strict_loads(path.read_text("utf-8")) if path.exists() else None

    def prepare_demo(self):
        directory = self.root / "versions"
        directory.mkdir(exist_ok=True)
        with (directory / "demo.lock").open("a+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if pair := self.demo_pair():
                return pair
            pair = {}
            with TemporaryDirectory(dir=directory) as temporary:
                config_path = Path(temporary) / "config.json"
                config = self.contracts.strict_loads(BUILD_CONFIG.read_text("utf-8"))
                for name, config_override in (("baseline", {}), ("candidate", {"advanced_visual_relation_rules": "all"})):
                    write_json(config_path, config | config_override)
                    artifact_id = f"demo-{uuid4().hex}"
                    target = self.root / "artifacts" / artifact_id
                    BuildWorkflow(self.contracts, self.path_digest, make_tools).run(OFFICIAL_RULES, config_path, target)
                    pair[name] = self._register_directory(target, artifact_id, parent_id=pair.get("baseline"))["artifact_id"]
            atomic_json(directory / "demo.json", pair)
            return pair

    def historical_comparison(self):
        tasks = self.contracts.read_rows(SAMPLE_INPUT, False)
        baseline = self.contracts.read_rows(DEMO_DIR / "predictions.jsonl", False)
        candidate = self.contracts.read_rows(DEMO_DIR.parent / "visual" / "predictions.jsonl", False)
        ids = {row["audit_unit_id"] for row in baseline} & {row["audit_unit_id"] for row in candidate}
        tasks = [row for row in tasks if row["audit_unit_id"] in ids]
        refs = [row for row in self.contracts.read_rows(PUBLIC_GOLD, False) if row["audit_unit_id"] in ids]
        report = self._compare({"repair": tasks}, {"baseline_repair": baseline, "candidate_repair": candidate},
                               {"repair": refs})
        return report["repair"]

    def assess(self, baseline_id, candidate_id, source):
        baseline, old_policy = self.verify(baseline_id)
        candidate, new_policy = self.verify(candidate_id)
        if candidate["parent_artifact_id"] != baseline_id or candidate_id.startswith("demo-"):
            raise ValueError("请选择该正式基线的候选版本")
        if baseline["sha256"] == candidate["sha256"]:
            raise ValueError("候选与基线的目录哈希相同")
        source = Path(source).expanduser().absolute()
        tasks, references, predictions, digests = {}, {}, {}, {}
        for name in SET_NAMES:
            paths = {
                "inputs": source / f"{name}.inputs.jsonl",
                "references": source / f"{name}.references.jsonl",
                "baseline": source / f"{name}.baseline.jsonl",
                "candidate": source / f"{name}.candidate.jsonl",
            }
            payload = {}
            for label, path in paths.items():
                raw = self.contracts.regular_bytes(path)
                digests[path.name] = sha256(raw).hexdigest()
                # Read the same bytes whose digest is recorded.
                with TemporaryDirectory() as temporary:
                    frozen = Path(temporary) / path.name
                    frozen.write_bytes(raw)
                    payload[label] = self.contracts.read_rows(frozen, False)
            tasks[name], references[name] = payload["inputs"], payload["references"]
            expected = {row["audit_unit_id"] for row in tasks[name]}
            if expected != {row["audit_unit_id"] for row in references[name]}:
                raise ValueError(f"{name} 的任务和参考答案 ID 不完整")
            for label in ("baseline", "candidate"):
                rows = payload[label]
                if any(not isinstance(row, dict) or row.get("audit_unit_id") not in expected for row in rows):
                    raise ValueError(f"{name} 的 {label} 预测中存在未知审核单元")
                predictions[f"{label}_{name}"] = rows
        if {row["audit_unit_id"] for row in tasks["repair"]} & {row["audit_unit_id"] for row in tasks["protected"]}:
            raise ValueError("反馈集和保护集含相同审核单元")
        versions = {side: {key: policy["artifact_version"] for key in policy["rules"]}
                    for side, policy in (("baseline", old_policy), ("candidate", new_policy))}
        report = self._compare(tasks, {"predictions": predictions, "versions": versions}, references)
        evidence = {"baseline": baseline_id, "baseline_sha256": baseline["sha256"],
                    "candidate": candidate_id, "candidate_sha256": candidate["sha256"],
                    "file_sha256": digests, "comparison": report}
        atomic_json(self._assessment_path(candidate_id), evidence)
        return evidence

    def _compare(self, inputs, outputs, references):
        report = run_plugin(COMPARATOR, inputs, outputs, references, protocol_dir=protocol_directory())
        if report["errors"]:
            raise ValueError(f"官方比较失败 · {report['errors']}")
        return report["metrics"]

    def _assessment_path(self, artifact_id):
        return local_path(self.root, f"versions/{artifact_id}.json")

    def assessment(self, artifact_id):
        path = self._assessment_path(artifact_id)
        return self.contracts.strict_loads(path.read_text("utf-8")) if path.exists() else None

    def activate(self, artifact_id, *, expected):
        artifact, _ = self.verify(artifact_id)
        pair = self.demo_pair() or {}
        parent_id = artifact["parent_artifact_id"]
        if artifact_id in pair.values():
            if self.batches.runs.mode != "demo":
                raise ValueError("当前环境使用真实网关，请选择已通过验收门槛的正式版本")
            if expected is not None and expected not in pair.values():
                raise ValueError("当前指针绑定正式版本，请在独立演示数据库操作")
            if parent_id is not None and expected != parent_id:
                raise ValueError("请先激活演示基线")
        elif parent_id or expected is not None:
            evidence = self.assessment(artifact_id)
            if (not evidence or evidence["candidate"] != artifact_id or evidence["baseline"] != expected
                    or evidence["candidate_sha256"] != artifact["sha256"]
                    or evidence["baseline_sha256"] != self.verify(expected)[0]["sha256"]
                    or not evidence["comparison"]["promotion_eligible"]):
                raise ValueError("请用当前基线完成官方门槛比较，且候选须通过后才能激活")
        with open_database(self.db) as connection:
            return ProductStore(connection).activate("active", artifact_id, expected_artifact_id=expected)

    def rollback(self, artifact_id, *, expected):
        artifact, _ = self.verify(artifact_id)
        with open_database(self.db) as connection:
            ProductStore(connection).rollback("active", artifact_id, expected_artifact_id=expected)
        return artifact

    def infer_options(self, artifact_id):
        from audit_product.services.batches import public_examples

        _, policy = self.verify(artifact_id)
        return [key for key in sorted(public_examples(self.contracts)) if key in policy["rules"]]
