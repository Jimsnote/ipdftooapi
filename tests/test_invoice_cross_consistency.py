"""Web / API / Skill 发票规则跨端一致性测试（P2-5）。"""
import importlib
import json
import sys
from contextlib import contextmanager
from pathlib import Path

from app.services.invoice_dedup import (
    add_amounts,
    clean_amount,
    cn_date_from_text,
    date_from_file_name,
    excel_text,
    is_classic_code,
    is_valid_e_invoice_no,
    make_key,
    normalize_text,
)
from app.services.invoice_extract import extract_bytes

REPO_ROOT = Path(__file__).resolve().parents[3]
GOLDEN_PATH = Path(__file__).resolve().parent / "fixtures" / "invoice_rules_golden.json"
TRACKED_SKILLS = ("invoice-ledger", "invoice-rename", "invoice-toolkit-pro")


def _load_golden() -> dict:
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))


@contextmanager
def _use_skill_invoice_core(skill_name: str):
    """在上下文期间将指定 Skill 的 scripts/invoice_core 挂载到隔离模块空间。"""
    scripts_dir = str(REPO_ROOT / "skills" / skill_name / "scripts")
    saved_modules = {
        k: v
        for k, v in sys.modules.items()
        if k == "invoice_core" or k.startswith("invoice_core.")
    }
    for k in list(saved_modules):
        sys.modules.pop(k, None)
    sys.path.insert(0, scripts_dir)
    try:
        pkg = importlib.import_module("invoice_core")
        base_mod = importlib.import_module("invoice_core.base")
        yield pkg, base_mod
    finally:
        if scripts_dir in sys.path:
            sys.path.remove(scripts_dir)
        for k in list(sys.modules):
            if k == "invoice_core" or k.startswith("invoice_core."):
                sys.modules.pop(k, None)
        sys.modules.update(saved_modules)


def test_api_dedup_keys_match_golden_contract():
    golden = _load_golden()

    for c in golden["normalize_text"]:
        assert normalize_text(c["input"]) == c["expected"]
    for c in golden["clean_amount"]:
        assert clean_amount(c["input"]) == c["expected"]
    for c in golden["add_amounts"]:
        assert add_amounts(c["a"], c["b"]) == c["expected"]
    for c in golden["is_valid_e_invoice_no"]:
        assert is_valid_e_invoice_no(c["input"]) is c["expected"]
    for c in golden["is_classic_code"]:
        assert is_classic_code(c["input"]) is c["expected"]
    for c in golden["make_key"]:
        assert make_key(c["number"], c["code"]) == c["expected"]
    for c in golden["date_from_file_name"]:
        assert date_from_file_name(c["input"]) == c["expected"]
    for c in golden["cn_date_from_text"]:
        assert cn_date_from_text(c["input"]) == c["expected"]
    for c in golden["excel_text"]:
        assert excel_text(c["input"]) == c["expected"]


def test_api_and_tracked_skills_extract_xml_consistently():
    golden = _load_golden()

    for case in golden["extract_xml"]:
        xml_bytes = case["xml"].encode("utf-8")
        exp = case["expected"]

        api_rec = extract_bytes(xml_bytes, case["name"], ".xml")
        for field, expected_val in exp.items():
            assert getattr(api_rec, field) == expected_val, (
                f"API mismatch on {case['name']}.{field}"
            )

    for skill_name in TRACKED_SKILLS:
        with _use_skill_invoice_core(skill_name) as (pkg, base_mod):
            for case in golden["extract_xml"]:
                xml_bytes = case["xml"].encode("utf-8")
                exp = case["expected"]
                skill_rec = pkg.extract_bytes(xml_bytes, case["name"], ".xml")
                for field, expected_val in exp.items():
                    assert getattr(skill_rec, field) == expected_val, (
                        f"{skill_name} mismatch on {case['name']}.{field}"
                    )
            assert base_mod.clean_amount("¥-1,234.5") == "-1234.50"
            assert base_mod.normalize_cn_date("2026-13-40") is None


def test_tracked_skills_invoice_core_in_sync():
    """已跟踪的三个 Skill 副本间 invoice_core 必须严格一致，防止发布漂移。"""
    files = ("base.py", "xml_adapter.py", "ofd_adapter.py", "pdf_adapter.py")
    for fname in files:
        contents = {}
        for skill_name in TRACKED_SKILLS:
            path = (
                REPO_ROOT / "skills" / skill_name / "scripts" / "invoice_core" / fname
            )
            contents[skill_name] = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        unique_versions = set(contents.values())
        assert len(unique_versions) == 1, f"{fname} 在已跟踪 Skill 间存在漂移"
