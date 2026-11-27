from types import SimpleNamespace

from app.services.pdf_to_word import PDFToWordConverter  # noqa: F401
from pdf2docx.page.RawPageFitz import RawPageFitz


def test_zero_area_text_span_is_skipped_without_division_error():
    zero_area = {"bbox": (10, 10, 10, 30), "font": "TestFont", "text": "x"}
    raw = {"blocks": [{"lines": [{"spans": [zero_area]}]}]}

    class FakeEngine:
        def get_text(self, *args, **kwargs):
            return raw

        def get_texttrace(self):
            return [{"type": 3, "bbox": zero_area["bbox"], "font": "TestFont"}]

    page = SimpleNamespace(page_engine=FakeEngine())
    blocks = RawPageFitz._preprocess_text(page, ocr=0)
    assert blocks == raw["blocks"]


def test_cmyk_pixmap_is_normalized_to_rgb_png():
    import pymupdf as fitz
    from pdf2docx.image.ImagesExtractor import ImagesExtractor

    pixmap = fitz.Pixmap(fitz.csCMYK, fitz.IRect(0, 0, 2, 2))
    result = ImagesExtractor._to_raw_dict(pixmap, fitz.Rect(0, 0, 1, 1))

    assert result["width"] == 2
    assert result["height"] == 2
    assert result["image"].startswith(b"\x89PNG\r\n\x1a\n")
    decoded = fitz.Pixmap(result["image"])
    assert decoded.colorspace.n == fitz.csRGB.n
    assert decoded.alpha == 0


def test_cmyk_pixmap_with_alpha_preserves_transparency():
    import pymupdf as fitz
    from pdf2docx.image.ImagesExtractor import ImagesExtractor

    pixmap = fitz.Pixmap(fitz.csCMYK, fitz.IRect(0, 0, 2, 2), True)
    result = ImagesExtractor._to_raw_dict(pixmap, fitz.Rect(0, 0, 2, 2))
    decoded = fitz.Pixmap(result["image"])

    assert decoded.colorspace.n == fitz.csRGB.n
    assert decoded.alpha == 1


def test_unrelated_pixmap_error_is_not_hidden():
    import pymupdf as fitz
    import pytest
    from pdf2docx.image.ImagesExtractor import ImagesExtractor

    class BrokenPixmap:
        width = 1
        height = 1
        alpha = False

        def tobytes(self):
            raise RuntimeError("unrelated image error")

    with pytest.raises(RuntimeError, match="unrelated image error"):
        ImagesExtractor._to_raw_dict(BrokenPixmap(), fitz.Rect(0, 0, 1, 1))
