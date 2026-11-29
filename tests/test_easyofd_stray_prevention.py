"""easyofd 防 cwd 残留补丁与历史残留清理脚本测试。"""
import base64
import io
import os
import time
import zipfile
from pathlib import Path

from app.services.ofd_converter import OFDConverter
from scripts.cleanup_easyofd_strays import cleanup_strays


def _build_minimal_ofd(bad_xml: bool = False) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "OFD.xml",
            (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<ofd:OFD xmlns:ofd="http://www.ofdspec.org/2016" Version="1.1" DocType="OFD">'
                "<ofd:DocBody>"
                "<ofd:DocInfo><ofd:DocID>1</ofd:DocID></ofd:DocInfo>"
                "<ofd:DocRoot>Doc_0/Document.xml</ofd:DocRoot>"
                "</ofd:DocBody>"
                "</ofd:OFD>"
            ),
        )
        zf.writestr(
            "Doc_0/Document.xml",
            (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<ofd:Document xmlns:ofd="http://www.ofdspec.org/2016">'
                "<ofd:CommonData>"
                "<ofd:MaxUnitID>10</ofd:MaxUnitID>"
                "<ofd:PageArea><ofd:PhysicalBox>0 0 210 297</ofd:PhysicalBox></ofd:PageArea>"
                "</ofd:CommonData>"
                "<ofd:Pages><ofd:Page ID=\"1\" BaseLoc=\"Pages/Page_0/Content.xml\"/></ofd:Pages>"
                "</ofd:Document>"
            ),
        )
        if bad_xml:
            content_xml = "<ofd:Page><unclosed>"
        else:
            content_xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<ofd:Page xmlns:ofd="http://www.ofdspec.org/2016">'
                "<ofd:Content><ofd:Layer ID=\"2\"/></ofd:Content>"
                "</ofd:Page>"
            )
        zf.writestr("Doc_0/Pages/Page_0/Content.xml", content_xml)
    return buf.getvalue()


def test_ofd_conversion_leaves_no_cwd_strays_on_success_and_error(tmp_path, monkeypatch):
    work_dir = tmp_path / "dir.with.dots"
    work_dir.mkdir()
    monkeypatch.chdir(work_dir)

    good_ofd = tmp_path / "good.ofd"
    good_ofd.write_bytes(_build_minimal_ofd(bad_xml=False))
    good_pdf = tmp_path / "good.pdf"
    ok, _ = OFDConverter().ofd_to_pdf(str(good_ofd), str(good_pdf))
    assert ok is True
    assert good_pdf.exists() and good_pdf.stat().st_size > 100
    assert list(work_dir.iterdir()) == []

    bad_ofd = tmp_path / "bad.ofd"
    bad_ofd.write_bytes(_build_minimal_ofd(bad_xml=True))
    bad_pdf = tmp_path / "bad.pdf"
    ok_bad, _ = OFDConverter().ofd_to_pdf(str(bad_ofd), str(bad_pdf))
    assert ok_bad is False
    assert list(work_dir.iterdir()) == []


def test_font_tool_registers_in_tempdir_without_cwd_write(tmp_path, monkeypatch):
    from easyofd.draw.font_tools import FontTool

    work_dir = tmp_path / "cwd_font"
    work_dir.mkdir()
    monkeypatch.chdir(work_dir)

    font_path = Path(__file__).resolve().parents[1] / "app" / "assets" / "fonts" / "NotoSansSC-Regular.ttf"
    font_b64 = base64.b64encode(font_path.read_bytes()).decode("ascii")

    ft = FontTool()
    ft.register_font("SubDir/TestFont_StrayCheck.ttf", "TestFontStrayCheck", font_b64)
    assert "TestFontStrayCheck" in ft.FONTS
    assert list(work_dir.iterdir()) == []


def test_cleanup_easyofd_strays_guards_and_execution(tmp_path):
    old_ts = 1_700_000_000.0
    now_ts = old_ts + 7200.0  # 2 小时后

    stray_file = tmp_path / "12345_01234567-89ab-cdef-0123-456789abcdef.ofd"
    stray_file.write_bytes(b"stray")
    os.utime(stray_file, (old_ts, old_ts))

    stray_dir = tmp_path / "12345_01234567-89ab-cdef-0123-456789abcdef"
    stray_dir.mkdir()
    (stray_dir / "OFD.xml").write_text("<ofd:OFD/>", encoding="utf-8")
    os.utime(stray_dir, (old_ts, old_ts))

    recent_stray = tmp_path / "999_11111111-2222-3333-4444-555555555555.ofd"
    recent_stray.write_bytes(b"active")
    os.utime(recent_stray, (now_ts - 300.0, now_ts - 300.0))  # 5 分钟前，受保护

    normal_ofd = tmp_path / "sample.ofd"
    normal_ofd.write_bytes(b"keep")
    os.utime(normal_ofd, (old_ts, old_ts))

    bad_prefix = tmp_path / "123_not-a-uuid.ofd"
    bad_prefix.write_bytes(b"keep")
    os.utime(bad_prefix, (old_ts, old_ts))

    app_dir = tmp_path / "app"
    app_dir.mkdir()
    os.utime(app_dir, (old_ts, old_ts))

    # 1. dry-run 不删除任何文件
    dry = cleanup_strays(tmp_path, min_age_minutes=60, max_items=500, execute=False, now=now_ts)
    assert dry["executed"] is False
    assert dry["matched_total"] == 2
    assert dry["deleted_files"] == 0
    assert dry["deleted_dirs"] == 0
    assert stray_file.exists() and stray_dir.exists()

    # 2. max_items 上限截断
    capped = cleanup_strays(tmp_path, min_age_minutes=60, max_items=1, execute=False, now=now_ts)
    assert capped["truncated"] is True
    assert capped["selected_count"] == 1

    # 3. execute=True 只删除超龄且严格匹配项，保留近期与正常业务项
    res = cleanup_strays(tmp_path, min_age_minutes=60, max_items=500, execute=True, now=now_ts)
    assert res["executed"] is True
    assert res["deleted_files"] == 1
    assert res["deleted_dirs"] == 1
    assert not stray_file.exists()
    assert not stray_dir.exists()
    assert recent_stray.exists()
    assert normal_ofd.exists()
    assert bad_prefix.exists()
    assert app_dir.exists()
