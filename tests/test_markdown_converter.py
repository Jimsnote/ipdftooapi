import pytest
from pptx import Presentation

from app.services.markdown_converter import OfficeToMarkdownConverter


def _write_pptx(path):
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    slide.shapes.title.text = "第一页标题"
    slide.placeholders[1].text = "正文内容保持不变"
    presentation.save(path)


def test_unrecognized_shape_falls_back_to_ooxml_text(tmp_path):
    source = tmp_path / "input.pptx"
    output = tmp_path / "output.md"
    _write_pptx(source)
    converter = OfficeToMarkdownConverter()

    def fail_known_shape(_):
        raise NotImplementedError("Shape instance of unrecognized shape type")

    converter.md.convert = fail_known_shape
    result = converter.convert(str(source), str(output))

    text = output.read_text(encoding="utf-8")
    assert "第一页标题" in text
    assert "正文内容保持不变" in text
    assert result["char_count"] == len(text)


def test_unrelated_conversion_error_is_not_masked(tmp_path):
    converter = OfficeToMarkdownConverter()

    def fail_other(_):
        raise ValueError("other failure")

    converter.md.convert = fail_other
    with pytest.raises(ValueError, match="other failure"):
        converter.convert("unused.pptx", str(tmp_path / "output.md"))


def test_ooxml_fallback_rejects_textless_pptx(tmp_path):
    source = tmp_path / "empty.pptx"
    Presentation().save(source)
    converter = OfficeToMarkdownConverter()
    converter.md.convert = lambda _: (_ for _ in ()).throw(
        NotImplementedError("Shape instance of unrecognized shape type")
    )

    with pytest.raises(ValueError, match="未包含可提取的文本"):
        converter.convert(str(source), str(tmp_path / "output.md"))
