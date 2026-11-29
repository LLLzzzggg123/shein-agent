"""定义证据的值、可读状态和材料来源，并校验模型返回的结构。

Fact 保留原始值和 observed、absent、unreadable、occluded 等状态。
只有完整查看规定区域后才能把字段记为 absent。读不清和没检查属于证据不足。
Source 绑定任务内的 material_id、源页码和可选的归一化坐标。
decode_fact 检查类型和来源。decode_b001_evidence 在此基础上组织同一标签和证明文件的事实。
规则函数消费这些对象，官方结果里的证据引用也由这些对象生成。
"""

import json
from dataclasses import asdict, dataclass


STATUSES = {"observed", "absent", "unreadable", "occluded", "unknown", "conflicting", "not_inspected"}
STATUS_TEXT = {
    "absent": "检查范围完整可见，未发现",
    "unreadable": "不可读",
    "occluded": "被遮挡",
    "unknown": "无法确认",
    "conflicting": "读数不一致",
    "not_inspected": "未完成检查",
}

LABEL_FIELDS = {"voided": bool, "model": str, "material_number": str, "carrier": str, "connected": bool}
CERTIFICATE_FIELDS = {"voided": bool, "material_number": str, "covered_models": list, "start_date": str, "end_date": str}
SURVEY_FIELDS = {"package_photo": bool, "label_scan": bool, "certificate_scan": bool}
FIELD_NAMES = {
    "voided": "作废标记", "model": "标签型号", "material_number": "材料编号",
    "carrier": "标签载体", "connected": "附签与当前包装的连接",
    "covered_models": "证明覆盖型号", "start_date": "有效起始日", "end_date": "有效截止日",
    "package_photo": "当前包装实拍", "label_scan": "包装标签检查范围", "certificate_scan": "证明文件检查范围",
}
VALUES = {
    "voided": {True: "已明确标注作废", False: "可见范围内无作废标记"},
    "carrier": {"outer_package": "印制或粘贴在外包装", "tag": "附签", "other": "其他载体"},
    "connected": {True: "可见实际连接", False: "可见附签未连到当前包装"},
    "package_photo": {True: "有包装实拍", False: "可见材料无法充当当前包装实拍"},
    "label_scan": {True: "已辨认全部可见标签", False: "范围不完整"},
    "certificate_scan": {True: "已辨认全部可见证件", False: "范围不完整"},
}


@dataclass(frozen=True)
class Source:
    material_id: str
    page_index: int
    bbox: tuple | None = None


@dataclass(frozen=True)
class Fact:
    field: str
    status: str
    raw_value: object
    sources: tuple[Source, ...] = ()

    @property
    def observed(self):
        return self.status == "observed"

    def references(self):
        value = STATUS_TEXT.get(self.status)
        if self.observed:
            value = VALUES[self.field][self.raw_value] if self.field in VALUES else self.raw_value
            if isinstance(value, tuple):
                value = ("、".join(value) if all(isinstance(item, str) for item in value)
                         else json.dumps(value, ensure_ascii=False))
        references = []
        for source in self.sources:
            ref = {"material_id": source.material_id, "page_index": source.page_index,
                   "fact": f"{FIELD_NAMES.get(self.field, self.field)}：{value}"}
            if source.bbox is not None:
                ref["bbox"] = list(source.bbox)
            references.append(ref)
        return references


@dataclass(frozen=True)
class B001Evidence:
    package_photo: Fact
    label_scan: Fact
    certificate_scan: Fact
    labels: tuple[dict, ...]
    certificates: tuple[dict, ...]

    @classmethod
    def empty(cls):
        return cls(*(Fact(field, "absent", None) for field in SURVEY_FIELDS), (), ())

    def trace(self):
        return asdict(self)


def _source(value, materials, contracts, prefix):
    if not isinstance(value, dict) or "page" not in value or set(value) - {"page", "bbox"}:
        raise ValueError(f"invalid_{prefix}_evidence_source")
    page = value["page"]
    if type(page) is not int or not 1 <= page <= len(materials):
        raise ValueError(f"invalid_{prefix}_evidence_page")
    bbox = value.get("bbox")
    if "bbox" in value and not contracts.bbox_ok(bbox):
        raise ValueError(f"invalid_{prefix}_evidence_bbox")
    material = materials[page - 1]
    return Source(material["material_id"], material["page_index"], tuple(bbox) if bbox else None)


def decode_fact(field, item, expected_type, materials, contracts, *, validate_value=None, prefix="b001"):
    if not isinstance(item, dict) or set(item) != {"status", "raw_value", "sources"}:
        raise ValueError(f"invalid_{prefix}_fact_structure {field}")
    status, value, refs = item["status"], item["raw_value"], item["sources"]
    if not isinstance(status, str) or status not in STATUSES or not isinstance(refs, list):
        raise ValueError(f"invalid_{prefix}_fact_status_or_sources {field}")
    if status in ("observed", "absent") and not refs:
        raise ValueError(f"missing_{prefix}_fact_source {field}")
    if status != "observed":
        if value is not None:
            raise ValueError(f"unexpected_{prefix}_raw_value {field}")
    elif (type(value) is not expected_type
          or (expected_type is str and not value.strip())
          or (validate_value is not None and not validate_value(value))):
        raise ValueError(f"invalid_{prefix}_raw_value {field}")
    if expected_type is list and status == "observed":
        value = tuple(value)
    return Fact(field, status, value, tuple(dict.fromkeys(_source(ref, materials, contracts, prefix) for ref in refs)))


def decode_b001_evidence(reply, materials, contracts):
    data = contracts.strict_loads(reply)
    if not isinstance(data, dict) or set(data) != {*SURVEY_FIELDS, "labels", "certificates"}:
        raise ValueError("invalid_b001_evidence_structure")

    def record(item, fields):
        if not isinstance(item, dict) or set(item) != set(fields):
            raise ValueError("invalid_b001_evidence_record")
        validators = {
            "carrier": lambda value: value in VALUES["carrier"],
            "covered_models": lambda value: bool(value) and all(isinstance(v, str) and v.strip() for v in value),
        }
        return {name: decode_fact(name, item[name], kind, materials, contracts,
                                  validate_value=validators.get(name)) for name, kind in fields.items()}

    def collection(key, fields, survey):
        if not isinstance(data[key], list) or (survey.status == "absent" and data[key]):
            raise ValueError(f"invalid_b001_inventory {key}")
        return tuple(record(item, fields) for item in data[key])

    survey = record({name: data[name] for name in SURVEY_FIELDS}, SURVEY_FIELDS)
    return B001Evidence(**survey,
                        labels=collection("labels", LABEL_FIELDS, survey["label_scan"]),
                        certificates=collection("certificates", CERTIFICATE_FIELDS, survey["certificate_scan"]))
