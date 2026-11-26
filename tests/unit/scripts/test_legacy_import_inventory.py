"""`FORK-L9-LEGACY-IMPORT` stage 1: the read-only inventory of PDF-proverka's data.

A small synthetic tree in the old system's layout is used. The cases check:
- the source PDF is found by its manifest and by both fallbacks, and a version without one is reported;
- a comparison stage document is listed while an assembly is not;
- the union of the two decision sources keys a decision by (object, document, version, item);
- a log entry without a version is resolved to the current version and says so;
- a numbering drift between the log's text and the latest findings is reported as `different`;
- nothing outside `--output` is written.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location("legacy_inventory", ROOT / "scripts/legacy_import/inventory.py")
assert SPEC and SPEC.loader
inventory = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = inventory  # dataclasses look the module up
SPEC.loader.exec_module(inventory)


def write(path: Path, data: object | bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    elif isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def build_tree(base: Path) -> tuple[Path, Path]:
    root = base / "objects"
    obj = root / "214_Alia"
    write(obj / "object.json", {"object_id": "o214", "display_name": "214. Alia"})
    doc = obj / "disciplines/EOM/documents/MZ"
    write(doc / "document.json", {"document_code": "MZ", "discipline": "EOM", "current_version": "v002"})
    write(doc / "current_version.txt", "v002")
    pdf = b"%PDF-1.4 mz v1"
    v1 = doc / "versions/v001"
    write(v1 / "01_input/MZ.pdf", pdf)
    write(v1 / "01_input/input_manifest.json", {"input_quad": [
        {"role": "pdf", "legacy_name": "MZ.pdf", "present": True, "sha256": hashlib.sha256(pdf).hexdigest()}]})
    write(v1 / "version.json", {"version_no": 1, "label": "V1"})
    write(v1 / "03_analysis/latest/03_findings.json", {"findings": [
        {"id": "F-001", "problem": "Ссылка на несуществующий ГОСТ", "description": "подробности"},
        {"id": "F-002", "problem": "Совсем другое замечание после перезапуска", "description": ""}]})
    write(v1 / "04_review/expert_review.json", {"reviewer": "", "decisions": [
        {"item_id": "F-001", "item_type": "finding", "decision": "rejected", "rejection_reason": "ГОСТ существует"},
        {"item_id": "F-003", "item_type": "finding", "decision": "", "rejection_reason": ""}]})
    v2 = doc / "versions/v002"
    write(v2 / "02_work/document.pdf", b"%PDF-1.4 mz v2")
    write(v2 / "version.json", {"version_no": 2, "label": "V2"})
    write(v2 / "03_analysis/latest/03_findings.json", {"findings": [{"id": "F-001", "problem": "Новое"}]})
    nopdf = obj / "disciplines/OV/documents/OV1"
    write(nopdf / "document.json", {"document_code": "OV1", "discipline": "OV", "current_version": "v001"})
    write(nopdf / "versions/v001/version.json", {"version_no": 1})
    ird = obj / "disciplines/IRD/documents/GPZU"
    write(ird / "document.json", {"document_code": "GPZU", "discipline": "IRD", "current_version": "v001"})
    write(ird / "versions/v001/01_input/GPZU.pdf", pdf)  # the same bytes as MZ v001
    cmp_obj = root / "313_LOT"
    write(cmp_obj / "object.json", {"object_id": "o313", "display_name": "313. ЛОТ"})
    stage_doc = cmp_obj / "comparison/stage_2/documents/VK2"
    write(stage_doc / "document.json", {"document_code": "VK2", "discipline": "VK", "kind": "comparison_source"})
    write(stage_doc / "current_version.txt", "v001")
    write(stage_doc / "versions/v001/01_input/VK2.pdf", b"%PDF-1.4 vk2")
    write(cmp_obj / "comparison/assemblies/asm_1/versions/v001/02_work/document.pdf", b"%PDF assembled")
    log = base / "decisions_log.json"
    write(log, {"entries": [
        {"object_id": "o214", "source_project": "MZ", "current_version_id": "v1", "item_id": "F-001",
         "item_type": "finding", "summary": "Ссылка на несуществующий ГОСТ", "expert_decision": "rejected",
         "expert_reviewer": "Кулик А.С.", "expert_date": "2026-05-07T10:00:00Z", "norm_refs": ["ПУЭ 1.7.101"]},
        {"object_id": "o214", "source_project": "MZ", "current_version_id": "v1", "item_id": "F-002",
         "item_type": "finding", "summary": "Замечание о кабельной проходке", "expert_decision": "accepted",
         "expert_reviewer": "Кулик А.С.", "expert_date": "2026-05-07T10:00:00Z"},
        {"object_id": "o214", "source_project": "MZ", "current_version_id": None, "item_id": "OPT-001",
         "item_type": "optimization", "summary": "Заменить модемы", "expert_decision": "rejected"},
        {"object_id": "o214", "source_project": "GONE", "current_version_id": "v1", "item_id": "F-009",
         "item_type": "finding", "summary": "Документ удалён", "expert_decision": "rejected"},
    ]})
    return root, log


def run(tmp_path: Path) -> tuple[list[dict], list[dict], dict, Path]:
    root, log = build_tree(tmp_path)
    out = tmp_path / "out"
    assert inventory.main(["--objects-root", str(root), "--decisions-log", str(log), "--output", str(out)]) == 0
    read = lambda name: [json.loads(line) for line in (out / name).read_text(encoding="utf-8").splitlines()]
    return read("versions.jsonl"), read("decisions.jsonl"), json.loads((out / "summary.json").read_text()), out


def test_versions_find_the_source_pdf_and_report_what_is_missing(tmp_path: Path) -> None:
    versions, _, summary, _ = run(tmp_path)
    by = {(v["object_folder"], v["document_code"], v["version_id"]): v for v in versions}
    assert set(by) == {("214_Alia", "MZ", "v001"), ("214_Alia", "MZ", "v002"), ("214_Alia", "OV1", "v001"),
                       ("214_Alia", "GPZU", "v001"), ("313_LOT", "VK2", "v001")}  # the assembly is not a source
    assert by[("214_Alia", "MZ", "v001")]["sha256_source"] == "manifest"
    assert "pdf_from_02_work" in by[("214_Alia", "MZ", "v002")]["anomalies"]
    assert by[("214_Alia", "MZ", "v002")]["is_current"] is True
    assert by[("214_Alia", "OV1", "v001")]["pdf_path"] is None and "no_pdf" in by[("214_Alia", "OV1", "v001")]["anomalies"]
    ird = by[("214_Alia", "GPZU", "v001")]
    assert ird["section_status"] == "pending"
    assert any(a.startswith("duplicate_pdf_of:214_Alia/MZ/v001") for a in ird["anomalies"])
    assert by[("313_LOT", "VK2", "v001")]["kind"] == "comparison_source"
    assert by[("313_LOT", "VK2", "v001")]["stage"] == "stage_2"
    assert summary["totals"]["versions"] == 5 and summary["totals"]["versions_with_pdf"] == 4


def test_decisions_are_the_union_of_both_sources(tmp_path: Path) -> None:
    _, decisions, summary, _ = run(tmp_path)
    by = {(d["document_code"], d["version_id"], d["item_id"]): d for d in decisions}
    both = by[("MZ", "v001", "F-001")]
    assert both["sources"] == ["log", "review"]
    assert both["reason"] == "ГОСТ существует" and both["reviewer"] == "Кулик А.С."
    assert both["text_check"] == "same" and both["norm_refs"] == ["ПУЭ 1.7.101"]
    drift = by[("MZ", "v001", "F-002")]
    assert drift["text_check"] == "different" and drift["text_source"] == "log"
    assumed = by[("MZ", "v002", "OPT-001")]
    assert assumed["version_resolution"] == "assumed_current"
    assert by[("GONE", "v001", "F-009")]["version_resolution"] == "document_missing"
    assert ("MZ", "v001", "F-003") not in by  # no verdict
    assert summary["decisions"]["skipped"] == {"no_verdict": 1}
    assert summary["totals"]["decisions"] == 4


def test_nothing_is_written_outside_the_output(tmp_path: Path) -> None:
    root, log = build_tree(tmp_path)
    before = {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
    out = tmp_path / "out"
    assert inventory.main(["--objects-root", str(root), "--decisions-log", str(log), "--output", str(out)]) == 0
    after = {p for p in tmp_path.rglob("*") if not p.is_relative_to(out)}
    assert after == set(before)
    assert all(p.stat().st_mtime_ns == before[p] for p in after if p.is_file())


def test_the_section_list_is_the_contracts() -> None:
    assert inventory.SECTION_CODES == frozenset(
        {"AR", "AI", "KM", "KJ", "OV", "EOM", "VK", "PT", "PB", "SS", "ITP", "GP", "TX", "POS", "PS"})
    assert "IRD" not in inventory.SECTION_CODES and "IRD" in inventory.PENDING_SECTIONS
