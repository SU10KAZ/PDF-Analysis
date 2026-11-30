"""`FORK-L9C`: the loader against real PostgreSQL and object storage.

The test needs ``DATABASE_URL`` (a database migrated to head) and the stack's ``S3_*`` names, like `tests/integration/recovery`,
and skips itself without them. It builds a small PDF-proverka tree from the repository's synthetic portal bundles. A fresh object
id per test keeps a repeated run from meeting an earlier one. The cases:

* the first load creates the object, both versions of one document, the stage document and the decisions;
* a repeat creates nothing and reports everything as already present;
* a PDF already loaded into the object is skipped, not loaded twice;
* a decision on a version without a PDF enters memory with no document, and one on a loaded version is linked to it;
* the old system changes after the load, and the repeat brings the difference over (`FORK-L9D`): a decision made since, a decision
  that changed, and another finding under a loaded number. A third pass changes nothing.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import uuid
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[3]
BUNDLES = ROOT / "fixtures/synthetic/ar/bundles"
sys.path.insert(0, str(ROOT / "scripts/legacy_import"))
SPEC = importlib.util.spec_from_file_location("legacy_load_it", ROOT / "scripts/legacy_import/load.py")
assert SPEC and SPEC.loader
load = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = load
SPEC.loader.exec_module(load)
inv = load.inv

NEEDED = ("DATABASE_URL", "S3_ENDPOINT_URL", "S3_REGION", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY", "S3_BUCKET")
pytestmark = pytest.mark.skipif(any(not os.environ.get(name) for name in NEEDED),
                                reason="needs DATABASE_URL (migrated) and the stack's S3_* names")


def write(path: Path, data: object | bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    elif isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def unpack(bundle: str, folder: Path, stem: str) -> None:
    """A synthetic portal bundle laid out as PDF-proverka keeps a version's input: the files under a new stem."""
    with zipfile.ZipFile(BUNDLES / bundle) as archive:
        for name in archive.namelist():
            original = Path(name).stem
            base = original.removesuffix("_blocks").removesuffix("_results")
            suffix = name[len(base):]
            write(folder / f"{stem}{suffix}", archive.read(name))


def tree(base: Path, object_id: str) -> tuple[Path, Path]:
    root = base / "objects"
    obj = root / "900_Test"
    write(obj / "object.json", {"object_id": object_id, "display_name": f"900. Тест загрузчика {object_id}"})
    doc = obj / "disciplines/AR/documents/АР-1"
    write(doc / "document.json", {"document_code": "АР-1", "discipline": "AR", "current_version": "v002"})
    write(doc / "current_version.txt", "v002")
    unpack("ar_baseline_minimal.zip", doc / "versions/v001/01_input", "АР-1 изм 0")
    unpack("pages_31.zip", doc / "versions/v002/01_input", "АР-1 изм 1")
    dup = obj / "disciplines/AR/documents/АР-1-копия"
    write(dup / "document.json", {"document_code": "АР-1-копия", "discipline": "AR", "current_version": "v001"})
    unpack("ar_baseline.zip", dup / "versions/v001/01_input", "АР-1-копия")  # the PDF of АР-1 v001
    nopdf = obj / "disciplines/OV/documents/ОВ-1"
    write(nopdf / "document.json", {"document_code": "ОВ-1", "discipline": "OV", "current_version": "v001"})
    write(nopdf / "versions/v001/version.json", {"version_no": 1})
    stage = obj / "comparison/stage_1/documents/АР-П"
    write(stage / "document.json", {"document_code": "АР-П", "discipline": "AR", "kind": "comparison_source"})
    unpack("image_only_with_block.zip", stage / "versions/v001/01_input", "АР-П")
    log = base / "decisions_log.json"
    write(log, {"entries": [
        {"object_id": object_id, "source_project": "АР-1", "current_version_id": "v2", "item_id": "F-001", "section": "AR",
         "item_type": "finding", "summary": "Не указан класс огнестойкости", "expert_decision": "rejected",
         "expert_reason": "Указан на листе 3", "severity": "КРИТИЧЕСКОЕ", "category": "fire_safety",
         "expert_reviewer": "Кулик А.С.", "expert_date": "2026-05-07T10:00:00Z", "norm_refs": ["СП 2.13130.2020"], "page": 3},
        {"object_id": object_id, "source_project": "ОВ-1", "current_version_id": "v1", "item_id": "F-002",
         "item_type": "finding", "summary": "Нет расчёта воздухообмена", "expert_decision": "accepted",
         "expert_date": "2026-05-08T10:00:00Z"},
    ]})
    return root, log


def plan(base: Path, object_id: str):
    root, log = tree(base, object_id)
    versions, objects = inv.inventory_versions(root, verify=False)
    decisions, _ = inv.inventory_decisions(root, log, versions, objects)
    return load.build_plan("900_Test", versions, decisions)


def test_load_repeat_duplicate_and_decisions(tmp_path: Path) -> None:
    from auditmanager.shared.db.config import DatabaseSettings, parse_database_url
    from auditmanager.shared.db.engine import create_database_engine

    object_id = f"t{uuid.uuid4().hex[:12]}"
    the_plan = plan(tmp_path, object_id)
    assert load.plan_summary(the_plan)["versions"] == {"load": 3, "duplicate_pdf": 1, "no_pdf": 1}

    first = load.apply_plan(the_plan, admin_login="admin", batch_id=f"it-{object_id}-1")
    assert first["versions"] == {"loaded": 3, "skipped:duplicate_pdf": 1, "skipped:no_pdf": 1}
    assert first["documents"] == 2  # АР-1 with two versions, and the stage document
    assert first["decisions"] == {"imported": 2, "with_document": 1, "without_document": 1}
    assert first["refusals"] == []

    again = load.apply_plan(the_plan, admin_login="admin", batch_id=f"it-{object_id}-2")
    assert again["project_uid"] == first["project_uid"] and again["project_replayed"] is True
    assert again["versions"] == {"replayed": 3, "skipped:duplicate_pdf": 1, "skipped:no_pdf": 1}
    assert again["decisions"] == {"already_present": 2, "with_document": 1, "without_document": 1}
    assert again["service_account_created"] is False

    engine = create_database_engine(DatabaseSettings(url=parse_database_url(os.environ["DATABASE_URL"])))
    with engine.connect() as connection:
        titles = connection.execute(text(
            "SELECT d.display_title, d.section, count(v.version_uid) FROM document d JOIN document_version v USING (document_uid) "
            "WHERE d.project_uid = :p GROUP BY 1, 2 ORDER BY 1"), {"p": first["project_uid"]}).all()
        assert [tuple(row) for row in titles] == [("АР-1", "AR", 2), ("АР-П · стадия 1", "AR", 1)]
        cases = connection.execute(text(
            "SELECT o.legacy_item_id, c.origin_source, c.origin_version_uid IS NOT NULL, c.section_code, c.data_class, d.verdict, "
            "d.origin_kind, d.source_decision_id IS NULL, o.legacy_reviewer "
            "FROM decision_memory_legacy_origin o JOIN decision_memory_case c USING (case_id) "
            "JOIN decision_memory_decision d USING (case_id) WHERE o.legacy_object_id = :o ORDER BY 1"), {"o": object_id}).all()
        assert [tuple(row) for row in cases] == [
            ("F-001", "legacy_import", True, "AR", "real", "rejected", "imported", True, "Кулик А.С."),
            ("F-002", "legacy_import", False, "OV", "real", "accepted", "imported", True, None),
        ]


def test_a_repeat_brings_over_what_the_old_system_changed(tmp_path: Path) -> None:
    from auditmanager.shared.db.config import DatabaseSettings, parse_database_url
    from auditmanager.shared.db.engine import create_database_engine

    object_id = f"t{uuid.uuid4().hex[:12]}"
    first = load.apply_plan(plan(tmp_path, object_id), admin_login="admin", batch_id=f"it-{object_id}-1")
    assert first["decisions"] == {"imported": 2, "with_document": 1, "without_document": 1} and first["refusals"] == []

    # PDF-proverka goes on working. АР-1 v002 is analysed again, so its numbers now name other findings, and reviewed; the expert decides
    # ОВ-1's F-002 again.
    obj = tmp_path / "objects/900_Test"
    ar = obj / "disciplines/AR/documents/АР-1/versions/v002"
    write(ar / "03_analysis/latest/03_findings.json", {"findings": [
        {"id": "F-001", "problem": "Ширина пути эвакуации меньше нормы", "solution": "Увеличить ширину", "norm": "СП 1.13130", "page": 7},
        {"id": "F-003", "problem": "Нет экспликации помещений", "solution": "Добавить экспликацию"}]})
    write(ar / "04_review/expert_review.json", {"reviewer": "Гривапш А. А.", "reviewed_at": "2026-11-13T12:46:27", "decisions": [
        {"item_id": "F-001", "item_type": "finding", "decision": "accepted", "rejection_reason": None, "timestamp": "2026-11-13T12:46:13"},
        {"item_id": "F-003", "item_type": "finding", "decision": "rejected", "rejection_reason": "Экспликация на листе 2",
         "timestamp": "2026-11-13T12:46:20"}]})
    write(obj / "disciplines/OV/documents/ОВ-1/versions/v001/04_review/expert_review.json", {"reviewer": "Калинина А.", "decisions": [
        {"item_id": "F-002", "item_type": "finding", "decision": "rejected", "rejection_reason": "Расчёт приложен",
         "timestamp": "2026-10-27T18:47:41"}]})

    root, log = obj.parent, tmp_path / "decisions_log.json"
    versions, objects = inv.inventory_versions(root, verify=False)
    decisions, _ = inv.inventory_decisions(root, log, versions, objects)
    changed = load.build_plan("900_Test", versions, decisions)
    assert load.plan_summary(changed)["decision_relations"] == {"split_log": 1, "split_review": 1, "re_decided": 1, "single": 1}

    second = load.apply_plan(changed, admin_login="admin", batch_id=f"it-{object_id}-2")
    assert second["refusals"] == []
    assert second["decisions"] == {"already_present": 1, "imported": 2, "revised": 1, "separate_finding": 1,
                                   "with_document": 3, "without_document": 1}
    third = load.apply_plan(changed, admin_login="admin", batch_id=f"it-{object_id}-3")
    assert third["refusals"] == []
    assert third["decisions"] == {"already_present": 4, "separate_finding": 1, "with_document": 3, "without_document": 1}

    separate = load.separate_item_id("F-001", "Ширина пути эвакуации меньше нормы")
    assert separate is not None and separate.startswith("F-001~") and len(separate) == len("F-001~") + 16
    engine = create_database_engine(DatabaseSettings(url=parse_database_url(os.environ["DATABASE_URL"])))
    with engine.connect() as connection:
        cases = connection.execute(text(
            "SELECT o.legacy_item_id, k.finding_text, v.current_verdict, v.decision_count, o.legacy_reviewer, o.import_batch_id "
            "FROM decision_memory_legacy_origin o JOIN decision_memory_content k USING (case_id) "
            "JOIN decision_memory_case_current v USING (case_id) WHERE o.legacy_object_id = :o ORDER BY 1"), {"o": object_id}).all()
        appended = connection.execute(text(
            "SELECT o.legacy_item_id, r.legacy_reviewer, r.import_batch_id, t.comment FROM decision_memory_legacy_decision r "
            "JOIN decision_memory_legacy_origin o USING (case_id) JOIN decision_memory_decision_text t USING (memory_decision_id) "
            "WHERE o.legacy_object_id = :o"), {"o": object_id}).all()
    assert [tuple(row) for row in cases] == [
        ("F-001", "Не указан класс огнестойкости", "rejected", 1, "Кулик А.С.", f"it-{object_id}-1"),      # the log's decision, untouched
        (separate, "Ширина пути эвакуации меньше нормы", "accepted", 1, "Гривапш А. А.", f"it-{object_id}-2"),  # the other finding
        ("F-002", "Нет расчёта воздухообмена", "rejected", 2, None, f"it-{object_id}-1"),                 # decided again
        ("F-003", "Нет экспликации помещений", "rejected", 1, "Гривапш А. А.", f"it-{object_id}-2"),         # decided since
    ]
    assert [tuple(row) for row in appended] == [("F-002", "Калинина А.", f"it-{object_id}-2", "Расчёт приложен")]
