import os

from docx import Document

from app.services import word_converter


def test_docx_resave_retry_when_libreoffice_produces_no_output(tmp_path, monkeypatch):
    input_path = tmp_path / "input.docx"
    output_path = tmp_path / "converted.pdf"
    doc = Document()
    doc.add_paragraph("normalization test")
    doc.save(str(input_path))
    monkeypatch.setattr(word_converter, "_find_libreoffice", lambda: "/bin/fake")
    calls = []

    def fake_run(cmd):
        calls.append(cmd[-1])
        if cmd[-1].endswith(".normalized.docx"):
            normalized_pdf = tmp_path / "input.normalized.pdf"
            normalized_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")

    monkeypatch.setattr(word_converter, "_run_libreoffice", fake_run)
    result = word_converter.WordConverter(str(input_path)).convert(str(output_path))

    assert result == str(output_path)
    assert output_path.read_bytes().startswith(b"%PDF-")
    assert calls == [str(input_path), str(tmp_path / "input.normalized.docx")]
    assert not (tmp_path / "input.normalized.docx").exists()


def test_pptx_resave_retry_when_libreoffice_produces_no_output(tmp_path, monkeypatch):
    from pptx import Presentation

    input_path = tmp_path / "input.pptx"
    output_path = tmp_path / "converted.pdf"
    presentation = Presentation()
    presentation.slides.add_slide(presentation.slide_layouts[0])
    presentation.save(str(input_path))
    monkeypatch.setattr(word_converter, "_find_libreoffice", lambda: "/bin/fake")
    calls = []

    def fake_run(cmd):
        calls.append(cmd[-1])
        if cmd[-1].endswith(".normalized.pptx"):
            (tmp_path / "input.normalized.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")

    monkeypatch.setattr(word_converter, "_run_libreoffice", fake_run)
    result = word_converter.WordConverter(str(input_path)).convert(str(output_path))

    assert result == str(output_path)
    assert output_path.read_bytes().startswith(b"%PDF-")
    assert calls == [str(input_path), str(tmp_path / "input.normalized.pptx")]
    assert not (tmp_path / "input.normalized.pptx").exists()


def test_crc_damaged_docx_maps_to_422_without_silent_repair(tmp_path, monkeypatch):
    import zipfile
    import pytest
    from app.core.exceptions import PDFProcessingError

    input_path = tmp_path / "damaged.docx"
    payload = b"JPEG-DATA-MARKER"
    with zipfile.ZipFile(input_path, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/media/image1.jpeg", payload)
    damaged = bytearray(input_path.read_bytes())
    position = damaged.index(payload)
    damaged[position] ^= 0xFF
    input_path.write_bytes(damaged)
    monkeypatch.setattr(
        word_converter, "_find_libreoffice", lambda: pytest.fail("损坏文件不应进入转换")
    )

    with pytest.raises(PDFProcessingError) as exc_info:
        word_converter.WordConverter(str(input_path)).convert(str(tmp_path / "out.pdf"))

    assert exc_info.value.status_code == 422
    assert "损坏" in exc_info.value.detail
    assert not (tmp_path / "out.pdf").exists()
