"""`FORK-L9-LEGACY-IMPORT` stage 1: the read-only inventory of PDF-proverka's data.

A small synthetic tree in the old system's layout is used. The cases check:
- the source PDF is found by its manifest and by both fallbacks, and a version without one is reported;
- a comparison stage document is listed while an assembly is not;
- the union of the two decision sources keys a decision by (object, document, version, item);
- a log entry without a version is resolved to the current version and says so;
- a numbering drift between the log's text and the latest findings is reported as `different`;
- nothing outside `--output` is written;
- a key held by both sources is one event, a re-decision (the later record whole) or two decisions about two findings
  (`FORK-L9D`, `R-159w`), and no row mixes two events;
- a log entry without a version goes to the version that holds its text, and never takes the place of an entry that names one.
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


# --- FORK-L9D: one decision from one record --------------------------------------------------------------------------------

REVIEWED = "2026-11-13T12:46:13"  # zone-less: the old server's Moscow time
LOGGED = "2026-05-06T08:36:15"


def relations_tree(base: Path) -> tuple[Path, Path]:
    """One document whose current version `v002` was re-analysed after the log stopped."""
    root = base / "objects"
    obj = root / "214_Alia"
    write(obj / "object.json", {"object_id": "o214", "display_name": "214. Alia"})
    doc = obj / "disciplines/AR/documents/AR1"
    write(doc / "document.json", {"document_code": "AR1", "discipline": "AR", "current_version": "v002"})
    write(doc / "current_version.txt", "v002")
    v2 = doc / "versions/v002"
    write(v2 / "01_input/AR1.pdf", b"%PDF-1.4 ar1 v2")
    write(v2 / "version.json", {"version_no": 2, "label": "V2"})
    write(v2 / "03_analysis/latest/03_findings.json", {"findings": [
        {"id": "F-001", "problem": "Неверифицированная ссылка на свод правил для электромобилей", "norm": "СП 506", "page": 4},
        {"id": "F-002", "problem": "Расход теплоносителя в таблице нагрузок не сходится", "solution": "Пересчитать"},
        {"id": "F-003", "problem": "Расход воздуха завес не обоснован", "solution": "Обосновать"},
        {"id": "F-004", "problem": "Противопожарные пояса показаны только на отдельных отметках", "norm": "СП 2.13130",
         "page": 39, "severity": "КРИТИЧЕСКОЕ", "category": "fire", "solution": "Показать пояса"},
        {"id": "F-005", "problem": "Тип лестничных клеток не подтверждён расчётом", "solution": "Подтвердить"},
        {"id": "F-006", "problem": "Уклоны кровли несогласованы между планом и разрезами"}]})
    write(v2 / "04_review/expert_review.json", {"reviewer": "Гривапш А. А.", "reviewed_at": "2026-11-13T12:46:27", "decisions": [
        # the same event as the log's, whose summary is worded differently
        {"item_id": "F-001", "decision": "rejected", "rejection_reason": "СП действовал", "timestamp": "2026-07-09T13:27:28.721Z"},
        # the same finding, decided again later, with a reason
        {"item_id": "F-002", "decision": "rejected", "rejection_reason": "Расход верен", "reviewer": "Калинина А.",
         "timestamp": "2026-10-27T18:47:41"},
        # the same finding, decided again later, with no reason of its own
        {"item_id": "F-003", "decision": "accepted", "rejection_reason": None, "reviewer": "Калинина А.",
         "timestamp": "2026-10-27T18:47:41"},
        # another finding under the number, another verdict
        {"item_id": "F-004", "decision": "rejected", "rejection_reason": "Пояс задан примечанием 5", "reviewer": "Гривапш А. А.",
         "timestamp": REVIEWED},
        # another finding under the number, the same verdict, months later
        {"item_id": "F-005", "decision": "accepted", "rejection_reason": None, "reviewer": "Гривапш А. А.", "timestamp": REVIEWED},
        # the same finding and verdict, re-affirmed later with a reason
        {"item_id": "F-006", "decision": "rejected", "rejection_reason": "Уклоны согласованы", "reviewer": "Гривапш А. А.",
         "timestamp": REVIEWED}]})
    entry = lambda item, summary, verdict, **more: {
        "object_id": "o214", "source_project": "AR1", "current_version_id": None, "item_id": item, "item_type": "finding",
        "summary": summary, "expert_decision": verdict, "expert_date": LOGGED, "expert_reviewer": "su10_registry", **more}
    log = base / "decisions_log.json"
    write(log, {"entries": [
        entry("F-001", "Ссылка на утративший силу свод правил", "rejected", expert_date="2026-07-09T13:27:28.721Z",
              expert_reviewer="Кульдяев Ф. С.", expert_reason="СП действовал", norm_refs=["СП 506.1311500.2021"], page=4),
        entry("F-002", "Расход теплоносителя в таблице нагрузок не сходится", "accepted"),
        entry("F-003", "Расход воздуха завес не обоснован", "rejected", expert_reason="Завесы подобраны по расчёту"),
        entry("F-004", "Противоречие назначения помещения 1.МОП.7", "accepted"),
        entry("F-005", "Нормативные требования к звукоизоляции без ссылки", "accepted"),
        entry("F-006", "Уклоны кровли несогласованы между планом и разрезами", "rejected", expert_reason="↩ перенос"),
    ]})
    return root, log


def relations(tmp_path: Path) -> tuple[dict[tuple[str, str], dict], dict]:
    root, log = relations_tree(tmp_path)
    out = tmp_path / "out"
    assert inventory.main(["--objects-root", str(root), "--decisions-log", str(log), "--output", str(out)]) == 0
    rows = [json.loads(line) for line in (out / "decisions.jsonl").read_text(encoding="utf-8").splitlines()]
    by: dict[tuple[str, str], dict] = {}
    for row in rows:
        assert (row["item_id"], row["relation"]) not in by
        by[(row["item_id"], row["relation"])] = row
    return by, json.loads((out / "summary.json").read_text())


def test_a_reworded_text_with_the_same_verdict_and_time_is_one_event(tmp_path: Path) -> None:
    by, _ = relations(tmp_path)
    row = by[("F-001", "one_event")]
    assert row["sources"] == ["log", "review"] and row["text_check"] == "different"
    assert row["text"] == "Ссылка на утративший силу свод правил" and row["text_source"] == "log"  # R-159i
    assert (row["verdict"], row["reason"], row["reviewer"]) == ("rejected", "СП действовал", "Кульдяев Ф. С.")
    assert row["norm_refs"] == ["СП 506.1311500.2021"] and row["page"] == 4
    assert row["recommendation"] == ""  # a renumbered item lends nothing


def test_a_finding_decided_again_is_the_later_record_whole(tmp_path: Path) -> None:
    by, summary = relations(tmp_path)
    with_reason = by[("F-002", "re_decided")]
    assert (with_reason["verdict"], with_reason["reason"]) == ("rejected", "Расход верен")
    assert (with_reason["reviewer"], with_reason["decided_at"]) == ("Калинина А.", "2026-10-27T18:47:41")
    assert with_reason["text_source"] == "log" and with_reason["recommendation"] == "Пересчитать"
    without_reason = by[("F-003", "re_decided")]
    assert without_reason["verdict"] == "accepted"
    assert without_reason["reason"] == "", "the reason of the earlier, opposite decision is not this decision's"
    assert without_reason["reviewer"] == "Калинина А."
    assert summary["decisions"]["skipped"]["superseded_in_source"] == 2


def test_two_findings_under_one_number_are_two_decisions_each_whole(tmp_path: Path) -> None:
    by, summary = relations(tmp_path)
    logged, reviewed = by[("F-004", "split_log")], by[("F-004", "split_review")]
    assert logged["sources"] == ["log"] and reviewed["sources"] == ["review"]
    assert (logged["text"], logged["verdict"], logged["reason"]) == ("Противоречие назначения помещения 1.МОП.7", "accepted", "")
    assert (logged["reviewer"], logged["decided_at"], logged["version_resolution"]) == ("su10_registry", LOGGED, "assumed_current")
    # the other finding's attributes are not lent to the log's decision
    assert (logged["norm_refs"], logged["page"], logged["severity"], logged["recommendation"]) == ([], None, "", "")
    assert reviewed["text"].startswith("Противопожарные пояса") and reviewed["text_source"] == "latest"
    assert (reviewed["verdict"], reviewed["reason"]) == ("rejected", "Пояс задан примечанием 5")
    assert (reviewed["reviewer"], reviewed["decided_at"], reviewed["version_resolution"]) == ("Гривапш А. А.", REVIEWED, "exact")
    assert (reviewed["norm_refs"], reviewed["page"], reviewed["severity"]) == (["СП 2.13130"], 39, "КРИТИЧЕСКОЕ")
    assert reviewed["recommendation"] == "Показать пояса"
    # the same verdict months apart is still two findings when the texts differ
    assert by[("F-005", "split_log")]["text"].startswith("Нормативные требования")
    assert by[("F-005", "split_review")]["text"].startswith("Тип лестничных клеток")
    assert summary["decisions"]["skipped"]["split_into_two"] == 2
    assert summary["decisions"]["by_relation"] == {"one_event": 2, "re_decided": 2, "split_log": 2, "split_review": 2}


def test_the_same_finding_and_verdict_re_affirmed_later_stays_one_decision(tmp_path: Path) -> None:
    by, _ = relations(tmp_path)
    row = by[("F-006", "one_event")]
    assert (row["verdict"], row["reason"]) == ("rejected", "Уклоны согласованы")
    assert (row["reviewer"], row["decided_at"]) == ("su10_registry", LOGGED)


def test_relate_reads_a_zone_less_time_as_moscow() -> None:
    review = {"decision": "rejected", "timestamp": "2026-07-09T16:27:30"}  # Moscow
    log = {"expert_decision": "rejected", "expert_date": "2026-07-09T13:27:28.721Z", "summary": "Один текст"}
    assert inventory.relate(review, log, {"text": "Совсем другой текст о другом"}) == "one_event"
    assert inventory.relate({**review, "timestamp": "2026-07-09T13:27:30"}, log, {"text": "Совсем другой текст о другом"}) == "split"
    assert inventory.relate({"decision": ""}, log, {"text": "Совсем другой текст о другом"}) == "one_event"


def matched_tree(base: Path, *, also_named: bool = False) -> tuple[Path, Path]:
    """`v001` holds a finding under `F-001`; `v002`, the current version, was analysed again and holds another one under that number.
    The log's entry is the decision on the first and names no version."""
    root = base / "objects"
    obj = root / "214_Alia"
    write(obj / "object.json", {"object_id": "o214", "display_name": "214. Alia"})
    doc = obj / "disciplines/AR/documents/AR1"
    write(doc / "document.json", {"document_code": "AR1", "discipline": "AR", "current_version": "v002"})
    write(doc / "current_version.txt", "v002")
    for version, number, problem, verdict, at in (
        ("v001", 1, "Противоречие назначения помещения 1.МОП.7", "accepted", LOGGED),
        ("v002", 2, "Противопожарные пояса показаны только на отдельных отметках", "rejected", REVIEWED),
    ):
        folder = doc / f"versions/{version}"
        write(folder / f"01_input/AR1_{version}.pdf", f"%PDF-1.4 ar1 {version}".encode())
        write(folder / "version.json", {"version_no": number, "label": version})
        write(folder / "03_analysis/latest/03_findings.json", {"findings": [{"id": "F-001", "problem": problem, "solution": "Исправить"}]})
        write(folder / "04_review/expert_review.json", {"reviewer": "Гривапш А. А.", "decisions": [
            {"item_id": "F-001", "decision": verdict, "rejection_reason": None, "timestamp": at}]})
    entries = [{"object_id": "o214", "source_project": "AR1", "current_version_id": None, "item_id": "F-001", "item_type": "finding",
                "summary": "Противоречие назначения помещения 1.МОП.7", "expert_decision": "accepted", "expert_date": LOGGED,
                "expert_reviewer": "Кулик А.С."}]
    if also_named:
        entries.append({**entries[0], "current_version_id": "v1", "expert_reviewer": "Другой эксперт"})
    log = base / "decisions_log.json"
    write(log, {"entries": entries})
    return root, log


def matched(tmp_path: Path, **options: bool) -> list[dict]:
    root, log = matched_tree(tmp_path, **options)
    out = tmp_path / "out"
    assert inventory.main(["--objects-root", str(root), "--decisions-log", str(log), "--output", str(out)]) == 0
    return [json.loads(line) for line in (out / "decisions.jsonl").read_text(encoding="utf-8").splitlines()]


def test_a_log_entry_without_a_version_belongs_to_the_version_that_holds_its_text(tmp_path: Path) -> None:
    rows = matched(tmp_path)
    by = {(row["version_id"], row["relation"]): row for row in rows}
    assert set(by) == {("v001", "one_event"), ("v002", "single")}, "one decision per version, not a second copy on the current one"
    first = by[("v001", "one_event")]
    assert first["version_resolution"] == "matched_version" and first["sources"] == ["log", "review"]
    assert (first["text"], first["verdict"], first["reviewer"], first["text_check"]) == (
        "Противоречие назначения помещения 1.МОП.7", "accepted", "Кулик А.С.", "same")
    current = by[("v002", "single")]
    assert current["sources"] == ["review"] and current["verdict"] == "rejected"
    assert current["text"].startswith("Противопожарные пояса") and current["version_resolution"] == "exact"


def test_a_log_entry_without_a_version_never_takes_the_place_of_one_that_names_it(tmp_path: Path) -> None:
    rows = matched(tmp_path, also_named=True)
    by = {(row["version_id"], row["relation"]): row for row in rows}
    assert by[("v001", "one_event")]["reviewer"] == "Другой эксперт" and by[("v001", "one_event")]["version_resolution"] == "exact"
    # the entry without a version stays on the current version by assumption, and is a decision of its own there
    assert by[("v002", "split_log")]["version_resolution"] == "assumed_current" and by[("v002", "split_log")]["reviewer"] == "Кулик А.С."
    assert by[("v002", "split_review")]["verdict"] == "rejected"
