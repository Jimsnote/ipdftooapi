"""P1 稳定性与可复现部署回归测试。"""
import asyncio
import io
import threading
import time
from pathlib import Path

import fitz
import pytest
from fastapi.testclient import TestClient

from app.core.concurrency import CrossProcessLock
from app.main import app


def _make_pdf_bytes(pages: int = 1) -> bytes:
    doc = fitz.open()
    for i in range(pages):
        p = doc.new_page(width=595.27, height=841.89)
        p.insert_text(fitz.Point(72, 100), f"page {i + 1}", fontsize=12)
    data = doc.tobytes()
    doc.close()
    return data


def test_id_photo_render_offloaded_to_worker_thread(tmp_path, monkeypatch):
    import app.routers.id_photo as id_photo_router
    from app.services.id_photo_renderer import IDPhotoRendererService

    monkeypatch.setattr(id_photo_router, "TEMP_DIR", str(tmp_path))
    loop_threads = []
    worker_threads = []
    orig_make_task_dir = id_photo_router.make_task_dir
    orig_render = IDPhotoRendererService.render_to_file

    def tracked_make_task_dir(base):
        loop_threads.append(threading.get_ident())
        return orig_make_task_dir(base)

    def tracked_render(payload, output_path):
        worker_threads.append(threading.get_ident())
        return orig_render(payload, output_path)

    monkeypatch.setattr(id_photo_router, "make_task_dir", tracked_make_task_dir)
    monkeypatch.setattr(IDPhotoRendererService, "render_to_file", staticmethod(tracked_render))

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/id-photo/render",
            json={
                "orientation": "portrait",
                "images": [],
                "texts": [
                    {
                        "id": "t1",
                        "x": 20,
                        "y": 20,
                        "text": "P1 Test",
                        "font_size": 5,
                        "color": "#000000",
                        "rotation": 0,
                    }
                ],
                "tiled_watermark": {
                    "text": "",
                    "font_size": 5,
                    "color": "#000000",
                    "opacity": 0.5,
                    "enabled": False,
                },
            },
        )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "completed"
    assert len(loop_threads) == 1 and len(worker_threads) == 1
    assert worker_threads[0] != loop_threads[0]


def test_pdf_analyze_offloaded_to_worker_thread(tmp_path, monkeypatch):
    import app.routers.pdf as pdf_router

    monkeypatch.setattr(pdf_router, "TEMP_DIR", str(tmp_path))
    loop_threads = []
    worker_threads = []
    orig_validate = pdf_router.validate_pdf
    orig_analyze = pdf_router._analyze_pdf_pages

    def tracked_validate(file):
        loop_threads.append(threading.get_ident())
        return orig_validate(file)

    def tracked_analyze(input_path):
        worker_threads.append(threading.get_ident())
        return orig_analyze(input_path)

    monkeypatch.setattr(pdf_router, "validate_pdf", tracked_validate)
    monkeypatch.setattr(pdf_router, "_analyze_pdf_pages", tracked_analyze)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/pdf/analyze",
            files={"file": ("sample.pdf", _make_pdf_bytes(2), "application/pdf")},
        )
    assert resp.status_code == 200, resp.text
    assert resp.json()["total_pages"] == 2
    assert len(loop_threads) == 1 and len(worker_threads) == 1
    assert worker_threads[0] != loop_threads[0]


def test_ofd_invoice_analyze_uses_async_process_pool(tmp_path, monkeypatch):
    import inspect
    import app.routers.ofd_invoice as ofd_invoice_router

    src = inspect.getsource(ofd_invoice_router)
    assert "convert_ofd_batch_async" in src
    assert "OFD_INVOICE_LOCK" not in src

    monkeypatch.setattr(ofd_invoice_router, "TEMP_DIR", str(tmp_path))
    called = []

    async def fake_convert_async(task_dir, ofd_items, original_names):
        called.append((task_dir, len(ofd_items), original_names))
        for global_idx, _ in ofd_items:
            Path(task_dir, f"invoice_{global_idx + 1:03d}.pdf").write_bytes(_make_pdf_bytes(1))

    monkeypatch.setattr(ofd_invoice_router, "convert_ofd_batch_async", fake_convert_async)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/ofd-invoice/analyze",
            files=[("files", ("inv.ofd", b"PK\x03\x04dummy", "application/octet-stream"))],
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total_count"] == 1
    assert body["invoices"][0]["filename"] == "inv.ofd"
    assert len(called) == 1


def test_cross_process_lock_sync_and_async_mutual_exclusion(tmp_path):
    lock = CrossProcessLock("p1-unit", lock_dir=str(tmp_path))

    active = 0
    max_active = 0
    guard = threading.Lock()

    def sync_worker():
        nonlocal active, max_active
        with lock:
            with guard:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.03)
            with guard:
                active -= 1

    threads = [threading.Thread(target=sync_worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert max_active == 1

    # 异常后自动释放
    with pytest.raises(RuntimeError):
        with lock:
            raise RuntimeError("boom")
    with lock:
        pass

    async def run_async_check():
        nonlocal active, max_active
        active = 0
        max_active = 0

        async def coro():
            nonlocal active, max_active
            async with lock.async_acquire():
                active += 1
                max_active = max(max_active, active)
                await asyncio.sleep(0.02)
                active -= 1

        await asyncio.gather(coro(), coro(), coro())
        assert max_active == 1

        with pytest.raises(RuntimeError):
            async with lock.async_acquire():
                raise RuntimeError("async boom")
        async with lock.async_acquire():
            pass

    asyncio.run(run_async_check())


def test_caj_dependency_versions_aligned():
    api_dir = Path(__file__).resolve().parents[1]
    root_req = (api_dir / "requirements.txt").read_text(encoding="utf-8")
    vendor_req = (api_dir / "vendor" / "caj2pdf" / "requirements.txt").read_text(encoding="utf-8")

    assert "PyPDF2==1.28.6" in root_req
    assert "PyPDF2==1.28.6" in vendor_req
    assert "PyPDF2==2.2.0" not in vendor_req
