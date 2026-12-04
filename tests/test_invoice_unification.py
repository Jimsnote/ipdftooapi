# -*- coding: utf-8 -*-
"""发票合并统一化阶段①回归：混合 PDF/OFD 分流（docs/INVOICE_MERGE_UNIFICATION_PLAN.md §5.1）。

覆盖统一端点 /api/v1/invoice/analyze 的三态上传：
- 纯 PDF（回归：与旧版行为一致）
- 混合 PDF + OFD（新增：.ofd 后缀走锁内转换+归一化，invoice_NNN.pdf 序号连续）
- 坏 OFD + 好 PDF → fail-fast 400（发票合并不允许部分成功）

OFD 样本缺失时相关用例自动跳过（样本目录同 test_ofd_rendering.py）。
TEMP_DIR 重定向到 pytest 临时目录，不污染项目 ./temp。
"""
import io
import os
import uuid

import pytest
from pypdf import PdfWriter
from fastapi.testclient import TestClient

fitz = pytest.importorskip("fitz")

from app.main import app  # noqa: E402

_SAMPLE_DIRS = [
    r"C:/home/小红书",
    os.path.normpath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "docs", "xml-invoice", "ofd")
    ),
]


def _find_ofd_sample():
    for d in _SAMPLE_DIRS:
        if not os.path.isdir(d):
            continue
        for name in sorted(os.listdir(d)):
            if name.lower().endswith(".ofd"):
                return name, os.path.join(d, name)
    return None, None


def _pdf_bytes(num_pages: int = 1) -> bytes:
    """生成带可见内容（红色矩形）的多页 PDF 字节流（A4 尺寸）。

    空白 PDF 在 paste_sheet 测试中渲染不出非白像素，无法断言几何。
    """
    doc = fitz.open()
    for _ in range(num_pages):
        page = doc.new_page(width=595.27, height=841.89)
        page.draw_rect(fitz.Rect(50, 50, 545, 790), color=(0.8, 0.1, 0.1), fill=(0.95, 0.85, 0.85))
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    return buf.getvalue()


@pytest.fixture
def client(tmp_path, monkeypatch):
    import app.routers.invoice as invoice_router
    import app.routers.ofd_invoice as ofd_router

    monkeypatch.setattr(invoice_router, "TEMP_DIR", str(tmp_path))
    monkeypatch.setattr(ofd_router, "TEMP_DIR", str(tmp_path))
    return TestClient(app)


OFD_NAME, OFD_PATH = _find_ofd_sample()
has_ofd = OFD_PATH is not None
pytestmark_ofd = pytest.mark.skipif(not has_ofd, reason="无 OFD 样本可用")


def test_mixed_analyze_pdf_only_regression(client):
    """纯 PDF：与旧版行为一致（回归保护）。"""
    r = client.post(
        "/api/v1/invoice/analyze",
        files=[
            ("files", ("a.pdf", _pdf_bytes(2), "application/pdf")),
            ("files", ("b.pdf", _pdf_bytes(1), "application/pdf")),
        ],
    )
    assert r.status_code == 200
    body = r.json()
    assert body["total_count"] == 2
    assert body["invoices"][0]["filename"] == "a.pdf"
    assert body["invoices"][0]["page_count"] == 2


@pytestmark_ofd
def test_mixed_analyze_pdf_plus_ofd(client):
    """混合批次：PDF×2 + OFD×1 → 3 条结果，序号连续对齐上传顺序。"""
    with open(OFD_PATH, "rb") as f:
        ofd_bytes = f.read()

    # 故意 OFD 放中间，验证序号对齐（invoice_002 是 OFD 转换产物）
    r = client.post(
        "/api/v1/invoice/analyze",
        files=[
            ("files", ("first.pdf", _pdf_bytes(1), "application/pdf")),
            ("files", (OFD_NAME, ofd_bytes, "application/octet-stream")),
            ("files", ("third.pdf", _pdf_bytes(1), "application/pdf")),
        ],
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total_count"] == 3
    # 返回顺序 = 上传顺序（含原始文件名）
    assert [inv["filename"] for inv in body["invoices"]] == ["first.pdf", OFD_NAME, "third.pdf"]
    # OFD 转换产物尺寸合理（归一化后 ~A4 宽度级别，非 MediaBox 放大态）
    ofd_w = body["invoices"][1]["width"]
    assert 200 < ofd_w < 1200, f"OFD 归一化后宽度异常: {ofd_w}"

    # task 目录里 3 个 invoice_NNN.pdf 序号连续
    task_id = body["task_id"]
    import app.routers.invoice as invoice_router

    task_dir = os.path.join(str(invoice_router.TEMP_DIR), task_id)
    pdfs = sorted(f for f in os.listdir(task_dir) if f.startswith("invoice_") and f.endswith(".pdf"))
    assert pdfs == ["invoice_001.pdf", "invoice_002.pdf", "invoice_003.pdf"], pdfs
    # OFD 原件另存 input_NNN.ofd 便于回溯
    inputs = [f for f in os.listdir(task_dir) if f.startswith("input_") and f.endswith(".ofd")]
    assert inputs == ["input_002.ofd"], inputs


@pytestmark_ofd
def test_mixed_merge_end_to_end(client):
    """混合批次 merge：analyze → merge → 输出 PDF 页数正确。"""
    with open(OFD_PATH, "rb") as f:
        ofd_bytes = f.read()

    r = client.post(
        "/api/v1/invoice/analyze",
        files=[
            ("files", ("a.pdf", _pdf_bytes(1), "application/pdf")),
            ("files", (OFD_NAME, ofd_bytes, "application/octet-stream")),
        ],
    )
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]

    r2 = client.post(
        "/api/v1/invoice/merge",
        data={"task_id": task_id, "per_page": 4, "margin": "standard",
              "crop_marks": "true", "page_numbers": "true"},
    )
    assert r2.status_code == 200, r2.text
    body = r2.json()
    assert body["status"] == "completed"
    assert body["file_count"] == 1

    dl = client.get(f"/api/v1/invoice/download/{task_id}?preview=true")
    assert dl.status_code == 200
    assert dl.content[:4] == b"%PDF"


@pytestmark_ofd
def test_mixed_analyze_bad_ofd_fail_fast(client):
    """坏 OFD + 好 PDF → 整批 400，错误信息指明第 N 个文件，中间产物已清理。

    注意：魔数拦截（非 ZIP 头）会在上传层直接 415，不进入转换流程；
    本用例构造「ZIP 头合法但内容非 OFD」的文件，覆盖转换层 fail-fast。
    """
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("dummy.txt", "not an ofd")
    bad_ofd_bytes = buf.getvalue()

    r = client.post(
        "/api/v1/invoice/analyze",
        files=[
            ("files", ("good.pdf", _pdf_bytes(1), "application/pdf")),
            ("files", ("fake.ofd", bad_ofd_bytes, "application/octet-stream")),
        ],
    )
    assert r.status_code == 400
    detail = r.json()["detail"]
    assert "第 2 个文件" in detail
    assert "fake.ofd" in detail

    # task 目录里不应残留半成品 invoice PDF（fail-fast 清理）
    # 400 响应体里没有 task_id，直接扫 TEMP_DIR 下无新增任务目录或其内无 invoice_*.pdf
    import app.routers.invoice as invoice_router

    leftover = []
    for d in os.listdir(str(invoice_router.TEMP_DIR)):
        td = os.path.join(str(invoice_router.TEMP_DIR), d)
        if os.path.isdir(td):
            for f in os.listdir(td):
                if f.startswith("invoice_") and f.endswith(".pdf"):
                    leftover.append(os.path.join(d, f))
    assert not leftover, f"fail-fast 未清理中间产物: {leftover}"


def test_ofd_endpoint_regression(client):
    """旧端点 /api/v1/ofd-invoice/analyze 行为不变（重构等价性）。"""
    if not has_ofd:
        pytest.skip("无 OFD 样本可用")
    with open(OFD_PATH, "rb") as f:
        ofd_bytes = f.read()
    r = client.post(
        "/api/v1/ofd-invoice/analyze",
        files=[("files", (OFD_NAME, ofd_bytes, "application/octet-stream"))],
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total_count"] == 1
    assert body["invoices"][0]["filename"] == OFD_NAME


# ---------- 阶段②：paste_sheet 凭证粘贴布局 ----------


def _merge_paste(client, num_invoices: int, per_page: int, binding_mm: float = 30):
    """辅助：上传 num_invoices 张 PDF → paste_sheet merge → 返回 (task_id, 输出 bytes)。"""
    files = [("files", (f"inv{i}.pdf", _pdf_bytes(1), "application/pdf")) for i in range(num_invoices)]
    r = client.post("/api/v1/invoice/analyze", files=files)
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]

    r2 = client.post(
        "/api/v1/invoice/merge",
        data={
            "task_id": task_id,
            "per_page": per_page,
            "margin": "standard",
            "crop_marks": "false",
            "page_numbers": "false",
            "layout": "paste_sheet",
            "binding_mm": binding_mm,
        },
    )
    return task_id, r2


def _slot_content_bounds(doc, page):
    """取页面内容区（排除左侧 gutter 死区后）非空白像素的范围。"""
    import numpy as np

    pix = page.get_pixmap(dpi=72)
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    nonwhite = (arr < 245).any(axis=2)
    ys, xs = nonwhite.nonzero()
    return (xs.min(), ys.min(), xs.max(), ys.max()) if len(xs) else None


def test_paste_sheet_4up_landscape_with_left_gutter(client):
    """4 张档：横版 A4 + 左 30mm 装订线死区 + 2×2 网格。"""
    task_id, r2 = _merge_paste(client, 4, per_page=4)
    assert r2.status_code == 200, r2.text

    dl = client.get(f"/api/v1/invoice/download/{task_id}?preview=true")
    doc = fitz.open(stream=dl.content, filetype="pdf")
    assert doc.page_count == 1
    page = doc[0]
    # 横版 A4（297×210mm ≈ 842×595pt，允许渲染容差）
    assert page.rect.width > page.rect.height, f"应为横版页: {page.rect}"
    assert abs(page.rect.width - 842) < 10 and abs(page.rect.height - 595) < 10

    # 左侧 30mm（约 85pt）装订线死区：内容不出现在 gutter 内
    bounds = _slot_content_bounds(doc, page)
    assert bounds is not None
    x_min = bounds[0]
    assert x_min >= 80, f"内容侵入左侧装订线（x_min={x_min}pt < 80pt）"
    doc.close()


def test_paste_sheet_2up_two_pages(client):
    """2 张档（2 列 1 行 portrait 槽 + 发票旋转90°）：3 张发票 → 2 页。"""
    task_id, r2 = _merge_paste(client, 3, per_page=2)
    assert r2.status_code == 200, r2.text
    assert r2.json()["file_count"] == 1

    dl = client.get(f"/api/v1/invoice/download/{task_id}?preview=true")
    doc = fitz.open(stream=dl.content, filetype="pdf")
    assert doc.page_count == 2
    for p in doc:
        assert p.rect.width > p.rect.height, "2 张档也应是横版页"
        bounds = _slot_content_bounds(doc, p)
        assert bounds is not None
        assert bounds[0] >= 80, f"内容侵入左侧装订线（x_min={bounds[0]}pt）"
    doc.close()


def test_paste_sheet_invalid_per_page_rejected(client):
    """粘贴模式 per_page 非 2/4 → 400 明确提示。"""
    files = [("files", ("inv.pdf", _pdf_bytes(1), "application/pdf"))]
    r = client.post("/api/v1/invoice/analyze", files=files)
    task_id = r.json()["task_id"]

    r2 = client.post(
        "/api/v1/invoice/merge",
        data={"task_id": task_id, "per_page": 6, "layout": "paste_sheet"},
    )
    assert r2.status_code == 400
    assert "2 张或 4 张" in r2.json()["detail"]


def test_paste_sheet_2up_side_by_side_geometry(client):
    """回归：2 张 200×150mm 横版发票在 paste_sheet 2 张档下应左右并排且放大贴合竖槽。"""
    import numpy as np

    def _landscape_invoice_bytes() -> bytes:
        doc = fitz.open()
        # 200×150mm ≈ 567×425pt（中国典型普票/专票横版比例 4:3）
        page = doc.new_page(width=567.0, height=425.0)
        page.draw_rect(
            fitz.Rect(4, 4, 563, 421),
            color=(0.75, 0.1, 0.1),
            fill=(0.96, 0.88, 0.88),
            width=2,
        )
        buf = io.BytesIO()
        doc.save(buf)
        doc.close()
        return buf.getvalue()

    files = [("files", (f"inv{i}.pdf", _landscape_invoice_bytes(), "application/pdf")) for i in range(2)]
    r = client.post("/api/v1/invoice/analyze", files=files)
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]

    r2 = client.post(
        "/api/v1/invoice/merge",
        data={
            "task_id": task_id,
            "per_page": 2,
            "margin": "standard",
            "crop_marks": "false",
            "page_numbers": "false",
            "layout": "paste_sheet",
            "binding_mm": 30,
        },
    )
    assert r2.status_code == 200, r2.text

    dl = client.get(f"/api/v1/invoice/download/{task_id}?preview=true")
    doc = fitz.open(stream=dl.content, filetype="pdf")
    try:
        assert doc.page_count == 1
        page = doc[0]
        assert page.rect.width > page.rect.height

        pix = page.get_pixmap(dpi=72)
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        nonwhite = (arr < 245).any(axis=2)
        ys_all, xs_all = nonwhite.nonzero()
        assert len(xs_all) > 0

        # 1) 左侧 30mm（~85pt）装订线保留空白
        assert xs_all.min() >= 80, f"内容侵入左侧装订线: x_min={xs_all.min()}"

        # 2) 内容横向覆盖右侧内容区主体（而非旧 Bug 的 ~191pt 中央窄条）
        total_span_x = int(xs_all.max() - xs_all.min())
        assert total_span_x > 600, f"内容未铺满右侧双槽: span_x={total_span_x}"

        # 3) 左右两张发票分别落在左右槽位，且中线（~449pt）处存在缝隙
        mid_x = 449
        left_y, left_x = nonwhite[:, :mid_x].nonzero()
        right_y, right_x = nonwhite[:, mid_x:].nonzero()
        assert len(left_x) > 0 and len(right_x) > 0, "左右槽位必须各自存在发票内容"

        left_xmax = int(left_x.max())
        right_xmin = int(mid_x + right_x.min())
        assert left_xmax < right_xmin, f"左右槽之间应有间隔: {left_xmax} vs {right_xmin}"

        # 4) 单张缩印发票达到设计竖槽尺寸范围（约 127×169mm ≈ 360×480pt）
        left_w = int(left_x.max() - left_x.min())
        left_h = int(left_y.max() - left_y.min())
        right_w = int(right_x.max() - right_x.min())
        right_h = int(right_y.max() - right_y.min())
        assert left_w >= 320 and left_h >= 430, f"左票尺寸异常偏小: {left_w}×{left_h}"
        assert right_w >= 320 and right_h >= 430, f"右票尺寸异常偏小: {right_w}×{right_h}"
    finally:
        doc.close()


def _measure_stacked_top_left_slot(
    client, per_page: int, count: int, cols: int, rows: int, rotate_flag: str
) -> tuple[int, int]:
    """合并 200×150mm 横版发票并测量竖版 A4 左上格（72 DPI）实际绘制尺寸。"""
    import numpy as np

    doc = fitz.open()
    page = doc.new_page(width=567.0, height=425.0)
    page.draw_rect(
        fitz.Rect(4, 4, 563, 421),
        color=(0.75, 0.1, 0.1),
        fill=(0.96, 0.88, 0.88),
        width=2,
    )
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    sample = buf.getvalue()

    files = [("files", (f"inv{i}.pdf", sample, "application/pdf")) for i in range(count)]
    r = client.post("/api/v1/invoice/analyze", files=files)
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]

    r2 = client.post(
        "/api/v1/invoice/merge",
        data={
            "task_id": task_id,
            "per_page": per_page,
            "margin": "standard",
            "crop_marks": "false",
            "page_numbers": "false",
            "layout": "stacked",
            "rotate_to_fit": rotate_flag,
        },
    )
    assert r2.status_code == 200, r2.text

    dl = client.get(f"/api/v1/invoice/download/{task_id}?preview=true")
    out_doc = fitz.open(stream=dl.content, filetype="pdf")
    try:
        assert out_doc.page_count == 1
        out_page = out_doc[0]
        assert out_page.rect.height > out_page.rect.width, "应保持竖版 A4"
        pix = out_page.get_pixmap(dpi=72)
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        nonwhite = (arr < 245).any(axis=2)
        qy, qx = nonwhite[: pix.height // rows, : pix.width // cols].nonzero()
        return int(qx.max() - qx.min()), int(qy.max() - qy.min())
    finally:
        out_doc.close()


def test_stacked_4up_vertical_enlarges_landscape_invoices(client):
    """标准竖版 A4 下，4 张档 rotate_to_fit=True 仅旋转放大横版发票，面积显著大于正放横排。"""
    horiz_w, horiz_h = _measure_stacked_top_left_slot(client, 4, 4, 2, 2, "false")
    vert_w, vert_h = _measure_stacked_top_left_slot(client, 4, 4, 2, 2, "true")
    assert horiz_w > horiz_h and horiz_h <= 220, f"4 张横排应保持横形小尺寸: {horiz_w}×{horiz_h}"
    assert vert_h > vert_w and vert_h >= 310, f"4 张竖排应旋转放大填充竖槽: {vert_w}×{vert_h}"


def test_stacked_9up_vertical_enlarges_landscape_invoices(client):
    """标准竖版 A4 下，9 张 3×3 档开启 rotate_to_fit 后旋转放大填充竖槽，避免字号过小。"""
    horiz_w, horiz_h = _measure_stacked_top_left_slot(client, 9, 2, 3, 3, "false")
    vert_w, vert_h = _measure_stacked_top_left_slot(client, 9, 2, 3, 3, "true")
    assert horiz_w > horiz_h and horiz_h <= 145, f"9 张横排应保持横形小尺寸: {horiz_w}×{horiz_h}"
    assert vert_h > vert_w and vert_h >= 210, f"9 张竖排应旋转放大填充竖槽: {vert_w}×{vert_h}"


def test_portrait_invoice_not_rotated_in_portrait_slots(client):
    """混传原本就是竖版的发票时，paste_sheet 2 张与 stacked 4 张竖排均不得误将其转横。"""
    import numpy as np

    def _rect_pdf(w: float, h: float) -> bytes:
        doc = fitz.open()
        page = doc.new_page(width=w, height=h)
        page.draw_rect(fitz.Rect(4, 4, w - 4, h - 4), color=(0.1, 0.2, 0.8), fill=(0.9, 0.92, 0.98), width=2)
        buf = io.BytesIO()
        doc.save(buf)
        doc.close()
        return buf.getvalue()

    files = [
        ("files", ("land.pdf", _rect_pdf(567.0, 425.0), "application/pdf")),
        ("files", ("port.pdf", _rect_pdf(425.0, 567.0), "application/pdf")),
    ]
    r = client.post("/api/v1/invoice/analyze", files=files)
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]

    # 1) stacked 4 张竖排：第 2 张原竖票在右上格保持竖向高大（不缩成 <= 210pt 的横条）
    r_stacked = client.post(
        "/api/v1/invoice/merge",
        data={
            "task_id": task_id,
            "per_page": 4,
            "crop_marks": "false",
            "page_numbers": "false",
            "layout": "stacked",
            "rotate_to_fit": "true",
        },
    )
    assert r_stacked.status_code == 200, r_stacked.text
    dl1 = client.get(f"/api/v1/invoice/download/{task_id}?preview=true")
    doc1 = fitz.open(stream=dl1.content, filetype="pdf")
    try:
        pix = doc1[0].get_pixmap(dpi=72)
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        nonwhite = (arr < 245).any(axis=2)
        ry, rx = nonwhite[: pix.height // 2, pix.width // 2 :].nonzero()
        rw, rh = int(rx.max() - rx.min()), int(ry.max() - ry.min())
        assert rh > rw and rh >= 300, f"stacked 竖槽中的原竖票被误转横: {rw}×{rh}"
    finally:
        doc1.close()

    # 2) paste_sheet 2 张档：第 2 张原竖票在右槽也保持竖向高大（不缩成 <= 280pt 的横条）
    r_paste = client.post(
        "/api/v1/invoice/merge",
        data={
            "task_id": task_id,
            "per_page": 2,
            "crop_marks": "false",
            "page_numbers": "false",
            "layout": "paste_sheet",
            "binding_mm": 30,
        },
    )
    assert r_paste.status_code == 200, r_paste.text
    dl2 = client.get(f"/api/v1/invoice/download/{task_id}?preview=true")
    doc2 = fitz.open(stream=dl2.content, filetype="pdf")
    try:
        pix = doc2[0].get_pixmap(dpi=72)
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        nonwhite = (arr < 245).any(axis=2)
        ry, rx = nonwhite[:, 449:].nonzero()
        rw, rh = int(rx.max() - rx.min()), int(ry.max() - ry.min())
        assert rh > rw and rh >= 420, f"paste_sheet 右槽中的原竖票被误转横: {rw}×{rh}"
    finally:
        doc2.close()


def test_paste_sheet_stacked_default_unchanged(client):
    """不传 layout → stacked 竖版 A4（向后兼容回归）。"""
    files = [("files", ("inv.pdf", _pdf_bytes(1), "application/pdf"))]
    r = client.post("/api/v1/invoice/analyze", files=files)
    task_id = r.json()["task_id"]

    r2 = client.post(
        "/api/v1/invoice/merge",
        data={"task_id": task_id, "per_page": 4},
    )
    assert r2.status_code == 200, r2.text

    dl = client.get(f"/api/v1/invoice/download/{task_id}?preview=true")
    doc = fitz.open(stream=dl.content, filetype="pdf")
    page = doc[0]
    assert page.rect.height > page.rect.width, f"默认应为竖版页: {page.rect}"
    doc.close()
