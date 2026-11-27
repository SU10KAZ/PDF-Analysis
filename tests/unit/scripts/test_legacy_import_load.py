"""`FORK-L9C`: the loader's pure parts.

These tests cover the key derivation, the bundle assembled from a version's own portal files, the plan of a dry run (what is loaded,
what is skipped and why) and the guard of ``--apply``. The load itself, against PostgreSQL and MinIO, is
`tests/integration/legacy_import/test_loader.py`.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/legacy_import"))
SPEC = importlib.util.spec_from_file_location("legacy_load", ROOT / "scripts/legacy_import/load.py")
assert SPEC and SPEC.loader
load = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = load
SPEC.loader.exec_module(load)
inv = load.inv


def write(path: Path, data: object | bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    elif isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def portal(folder: Path, stem: str, pdf: bytes) -> None:
    write(folder / f"{stem}.pdf", pdf)
    write(folder / f"{stem}_blocks.json", {"blocks": []})
    write(folder / f"{stem}_results.md", "# text")
    write(folder / f"{stem}_results.html", "<p>text</p>")


def build(base: Path) -> tuple[Path, Path]:
    root = base / "objects"
    obj = root / "213_Test"
    write(obj / "object.json", {"object_id": "o213", "display_name": "213. Тест"})
    doc = obj / "disciplines/EOM/documents/ЭО-1"
    write(doc / "document.json", {"document_code": "ЭО-1", "discipline": "EOM", "current_version": "v002"})
    write(doc / "current_version.txt", "v002")
    portal(doc / "versions/v001/01_input", "ЭО-1 изм 0", b"%PDF-1.4 one")
    portal(doc / "versions/v002/01_input", "ЭО-1 изм 1", b"%PDF-1.4 two")
    old = obj / "disciplines/AR/documents/АР-1"
    write(old / "document.json", {"document_code": "АР-1", "discipline": "AR", "current_version": "v001"})
    write(old / "versions/v001/01_input/АР-1.pdf", b"%PDF-1.4 old")
    write(old / "versions/v001/01_input/АР-1_result.json", {"pdf_path": "x", "pages": []})
    dup = obj / "disciplines/IRD/documents/ГПЗУ"
    write(dup / "document.json", {"document_code": "ГПЗУ", "discipline": "IRD", "current_version": "v001"})
    portal(dup / "versions/v001/01_input", "ГПЗУ", b"%PDF-1.4 one")  # the same bytes as ЭО-1 v001
    nopdf = obj / "disciplines/OV/documents/ОВ-1"
    write(nopdf / "document.json", {"document_code": "ОВ-1", "discipline": "OV", "current_version": "v001"})
    write(nopdf / "versions/v001/version.json", {"version_no": 1})
    stage = obj / "comparison/stage_2/documents/ВК-2"
    write(stage / "document.json", {"document_code": "ВК-2", "discipline": "VK", "kind": "comparison_source"})
    portal(stage / "versions/v001/01_input", "ВК-2", b"%PDF-1.4 stage")
    log = base / "decisions_log.json"
    write(log, {"entries": [
        {"object_id": "o213", "source_project": "ЭО-1", "current_version_id": "v1", "item_id": "F-001", "section": "EOM",
         "item_type": "finding", "summary": "Нет заземления", "expert_decision": "rejected", "severity": "КРИТИЧЕСКОЕ",
         "category": "grounding", "expert_reviewer": "Кулик А.С.", "expert_date": "2026-05-07T10:00:00Z"},
        {"object_id": "o213", "source_project": "ЭО-1", "current_version_id": "v1", "item_id": "F-002",
         "item_type": "finding", "summary": "", "expert_decision": "accepted", "expert_date": "2026-05-07T10:00:00Z"},
        {"object_id": "o213", "source_project": "ОВ-1", "current_version_id": "v1", "item_id": "F-003",
         "item_type": "finding", "summary": "Без PDF", "expert_decision": "rejected", "expert_date": "2026-05-08T10:00:00Z"},
    ]})
    return root, log


def plan_for(tmp_path: Path):
    root, log = build(tmp_path)
    versions, objects = inv.inventory_versions(root, verify=False)
    decisions, _ = inv.inventory_decisions(root, log, versions, objects)
    return load.build_plan("213_Test", versions, decisions)


def test_a_key_is_derived_from_the_legacy_key_only() -> None:
    key = load.derive_key("ver", "o213", "plain", None, "ЭО-1", "v001")
    assert key == load.derive_key("ver", "o213", "plain", None, "ЭО-1", "v001")
    assert key != load.derive_key("ver", "o213", "plain", None, "ЭО-1", "v002")
    assert key != load.derive_key("ver", "o214", "plain", None, "ЭО-1", "v001")
    assert key.isascii() and len(key) <= 128 and key.startswith("pdfp1:ver:")


def test_the_plan_loads_portal_versions_and_says_why_it_skips_the_rest(tmp_path: Path) -> None:
    plan = plan_for(tmp_path)
    by = {(v.document_code, v.version_id): v for v in plan.versions}
    # The plan walks documents by code, so ГПЗУ (ИРД) is the first holder of the shared bytes and ЭО-1 v001 their repeat.
    assert by[("ГПЗУ", "v001")].skip_reason is None and by[("ГПЗУ", "v001")].section == "IRD"
    duplicate = by[("ЭО-1", "v001")]
    assert duplicate.skip_reason == "duplicate_pdf" and duplicate.duplicate_of == "plain/-/ГПЗУ/v001"
    assert by[("ЭО-1", "v002")].skip_reason is None
    assert by[("АР-1", "v001")].skip_reason == "old_format"
    assert by[("ОВ-1", "v001")].skip_reason == "no_pdf"
    stage = by[("ВК-2", "v001")]
    assert stage.skip_reason is None and stage.title == "ВК-2 · стадия 2" and stage.section == "VK"
    assert plan.project_key == load.derive_key("prj", "o213")
    summary = load.plan_summary(plan)
    assert summary["versions"] == {"load": 3, "old_format": 1, "no_pdf": 1, "duplicate_pdf": 1}
    assert summary["documents_to_load"] == 3
    assert summary["decisions"] == {"import": 2, "no_text": 1}


def test_a_decision_carries_its_section_severity_and_category(tmp_path: Path) -> None:
    plan = plan_for(tmp_path)
    first = next(d for d in plan.decisions if d.row["item_id"] == "F-001")
    assert first.row["section"] == "EOM" and first.row["severity"] == "КРИТИЧЕСКОЕ" and first.row["category"] == "grounding"
    nopdf = next(d for d in plan.decisions if d.row["item_id"] == "F-003")
    assert nopdf.row["section"] == "OV"  # from the document, the log has none


def test_the_bundle_is_the_versions_own_files_under_their_own_names(tmp_path: Path) -> None:
    plan = plan_for(tmp_path)
    version = next(v for v in plan.versions if (v.document_code, v.version_id) == ("ЭО-1", "v002"))
    with load.bundle_file(version) as handle, zipfile.ZipFile(handle) as archive:
        names = sorted(archive.namelist())
        assert names == ["ЭО-1 изм 1.pdf", "ЭО-1 изм 1_blocks.json", "ЭО-1 изм 1_results.html", "ЭО-1 изм 1_results.md"]
        assert archive.read("ЭО-1 изм 1.pdf") == b"%PDF-1.4 two"


def test_apply_needs_a_rehearsal_database_or_the_copy_record(tmp_path: Path) -> None:
    url = "postgresql+psycopg://u:p@127.0.0.1:5432/stand"
    with pytest.raises(load.LoadRefused):
        load.check_target(url, rehearsal=False, copy_record=None)
    with pytest.raises(load.LoadRefused):
        load.check_target(url, rehearsal=True, copy_record=None)  # not a *_rehearsal database
    with pytest.raises(load.LoadRefused):
        load.check_target("postgresql+psycopg://u:p@db.example:5432/x_rehearsal", rehearsal=True, copy_record=None)
    assert load.check_target("postgresql+psycopg://u:p@127.0.0.1:5432/x_rehearsal", rehearsal=True, copy_record=None)["mode"] == "rehearsal"
    with pytest.raises(load.LoadRefused):
        load.check_target(url, rehearsal=False, copy_record=str(tmp_path / "absent.json"))
    record = tmp_path / "copy.json"
    record.write_text("{}", encoding="utf-8")
    assert load.check_target(url, rehearsal=False, copy_record=str(record))["mode"] == "real"


def test_a_time_without_a_zone_is_the_old_servers_moscow_time_and_counted() -> None:
    moment, naive = load.parse_time("2026-05-07T10:00:00")
    assert naive and moment.utcoffset().total_seconds() == 3 * 3600
    moment, naive = load.parse_time("2026-05-07T10:00:00.619Z")
    assert not naive


def test_latin_letters_inside_a_severity_word_are_read_as_cyrillic() -> None:
    assert load.normalise_severity("РЕКОMENDАТЕЛЬНОЕ") == "РЕКОМЕНДАТЕЛЬНОЕ"
    assert load.normalise_severity("РЕКОMENДАТЕЛЬНОЕ") == "РЕКОМЕНДАТЕЛЬНОЕ"
    assert load.normalise_severity("КРИТИЧЕСКОЕ") == "КРИТИЧЕСКОЕ"
    assert load.normalise_severity("НЕВЕДОМОЕ") == "НЕВЕДОМОЕ"
