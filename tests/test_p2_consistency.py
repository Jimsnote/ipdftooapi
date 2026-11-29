"""P2 一致性与可诊断性回归测试。"""
import io
import logging
from pathlib import Path

import fitz
from fastapi.testclient import TestClient

from app.config import settings
from app.core.file_security import make_task_dir
from app.main import app


def _make_pdf_bytes(text: str = "P2 test") -> bytes:
    doc = fitz.open()
    page = doc.new_page(width=595.27, height=841.89)
    page.insert_text(fitz.Point(72, 100), text, fontsize=12)
    data = doc.tobytes()
    doc.close()
    return data


def test_cors_exposes_custom_headers():
    origin = settings.CORS_ORIGINS[0] if settings.CORS_ORIGINS else "http://localhost:3000"
    with TestClient(app) as client:
        resp = client.get(
            "/api/v1/health",
            headers={"Origin": origin},
        )
    assert resp.status_code == 200
    exposed = {
        h.strip().lower()
        for h in resp.headers.get("access-control-expose-headers", "").split(",")
        if h.strip()
    }
    assert {"x-request-id", "x-redact-report", "payment-needed"} <= exposed


def test_request_logs_embed_request_id(tmp_path, monkeypatch):
    import app.routers.pdf as pdf_router

    monkeypatch.setattr(pdf_router, "TEMP_DIR", str(tmp_path))

    captured: list[str] = []
    target_logger = pdf_router.logger
    orig_handler = target_logger.handlers[0]

    class _ListHandler(logging.Handler):
        def emit(self, record):
            captured.append(self.format(record))

    capture_handler = _ListHandler()
    capture_handler.setFormatter(orig_handler.formatter)
    for flt in orig_handler.filters:
        capture_handler.addFilter(flt)

    target_logger.addHandler(capture_handler)
    try:
        with TestClient(app) as client:
            resp = client.post(
                "/api/v1/pdf/split",
                files={"file": ("doc.pdf", _make_pdf_bytes(), "application/pdf")},
                data={"mode": "all", "value": ""},
            )
    finally:
        target_logger.removeHandler(capture_handler)

    assert resp.status_code == 200
    rid = resp.headers["x-request-id"]
    assert any(f"[request_id={rid}]" in line for line in captured), captured


def test_download_explicit_candidates_for_organize_rotate_watermark(tmp_path, monkeypatch):
    import app.routers.pdf as pdf_router

    monkeypatch.setattr(pdf_router, "TEMP_DIR", str(tmp_path))
    pdf_bytes = _make_pdf_bytes("explicit")

    with TestClient(app) as client:
        for fname, stem in (
            ("organized.pdf", "我的整理文档"),
            ("rotated.pdf", "我的旋转文档"),
            ("watermarked.pdf", "我的水印文档"),
        ):
            task_id, task_dir = make_task_dir(str(tmp_path))
            # 放入字母序更靠前的干扰 PDF，验证显式候选优先级不被目录排序覆盖
            Path(task_dir, "aaa_distractor.pdf").write_bytes(b"%PDF-1.4\n%fake")
            Path(task_dir, fname).write_bytes(pdf_bytes)
            Path(task_dir, "upload_names.txt").write_text(f"{stem}.pdf\n", encoding="utf-8")

            resp = client.get(f"/api/v1/pdf/download/{task_id}")
            assert resp.status_code == 200
            assert resp.content == pdf_bytes
            disp = resp.headers.get("content-disposition", "")
            assert "%E6%88%91%E7%9A%84" in disp or stem in disp


def test_ofd_invoice_routes_emit_deprecation_headers(tmp_path, monkeypatch):
    import app.routers.ofd_invoice as ofd_invoice_router

    monkeypatch.setattr(ofd_invoice_router, "TEMP_DIR", str(tmp_path))

    async def fake_convert_async(task_dir, ofd_items, original_names):
        for global_idx, _ in ofd_items:
            Path(task_dir, f"invoice_{global_idx + 1:03d}.pdf").write_bytes(_make_pdf_bytes("inv"))

    monkeypatch.setattr(ofd_invoice_router, "convert_ofd_batch_async", fake_convert_async)

    with TestClient(app) as client:
        r1 = client.post(
            "/api/v1/ofd-invoice/analyze",
            files=[("files", ("a.ofd", b"PK\x03\x04test", "application/octet-stream"))],
        )
        assert r1.status_code == 200
        assert r1.headers.get("deprecation") == "true"
        assert "sunset" in r1.headers
        assert '</api/v1/invoice/analyze>; rel="successor-version"' == r1.headers.get("link")

        task_id = r1.json()["task_id"]
        r2 = client.post("/api/v1/ofd-invoice/merge", data={"task_id": task_id, "per_page": 1})
        assert r2.status_code == 200
        assert r2.headers.get("deprecation") == "true"
        assert '</api/v1/invoice/merge>; rel="successor-version"' == r2.headers.get("link")

        r3 = client.get(f"/api/v1/ofd-invoice/download/{task_id}")
        assert r3.status_code == 200
        assert r3.headers.get("deprecation") == "true"
        assert f'</api/v1/invoice/download/{task_id}>; rel="successor-version"' == r3.headers.get("link")


def test_temp_dir_unified_via_settings():
    from app.routers import (
        id_photo,
        invoice,
        invoice_extract,
        invoice_rename,
        ocr,
        ofd,
        ofd_invoice,
        pdf,
        skill_gateway,
    )
    from app.services import invoice_rename as invoice_rename_svc

    for mod in (
        id_photo,
        invoice,
        invoice_extract,
        invoice_rename,
        ocr,
        ofd,
        ofd_invoice,
        pdf,
        skill_gateway,
        invoice_rename_svc,
    ):
        assert mod.TEMP_DIR == settings.TEMP_DIR
    assert skill_gateway.DATA_DIR == settings.DATA_DIR
