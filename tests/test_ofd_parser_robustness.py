import base64
import io
import zipfile

from app.services.ofd_converter import _without_non_render_metadata_xml


def test_boundary_accepts_repeated_whitespace_without_changing_text():
    from easyofd.parser_ofd.file_content_parser import ContentFileParser

    parsed = ContentFileParser(
        {
            "ofd:Content": {
                "ofd:TextObject": {
                    "@ID": "1",
                    "@Boundary": "0  10\n20\t30",
                    "@Font": "1",
                    "@Size": "10",
                    "ofd:TextCode": {"#text": "原文 不变"},
                }
            }
        }
    )()

    assert parsed["text_list"][0]["pos"] == [0.0, 10.0, 20.0, 30.0]
    assert parsed["text_list"][0]["text"] == "原文 不变"


def test_empty_document_resource_is_treated_as_no_images():
    from easyofd.parser_ofd.file_docres_parser import DocumentResFileParser

    assert DocumentResFileParser(None)() == {}
    assert DocumentResFileParser("")() == {}


def test_empty_public_resource_has_no_fonts_or_drawparams():
    from easyofd.parser_ofd.file_publicres_parser import PublicResFileParser

    assert PublicResFileParser(None)() == {"font": {}, "drawparams": {}}


def test_non_render_metadata_xml_is_excluded_without_touching_other_entries():
    source = io.BytesIO()
    with zipfile.ZipFile(source, "w") as z:
        z.writestr("OFD.xml", "<ofd:OFD xmlns:ofd='http://www.ofdspec.org/2016'/>")
        z.writestr("Doc_0/Pages/Page_0/Content.xml", b"page-content")
        z.writestr("Doc_0/Tags/CustomTag.xml", b"<invalid:tag")
        z.writestr("Doc_0/Tags/Tag_Certificate.xml", "<cert:有效期（起始）/>".encode())
        z.writestr("Doc_1/CustomTag/CustomTag.xml", "<yh:有效期（起始）/>".encode())
        z.writestr("Doc_0/Tags/Other.xml", b"other-metadata")
        z.writestr("Doc_0/Signs/Signatures.xml", b"signature-data")

    encoded = base64.b64encode(source.getvalue()).decode()
    result = base64.b64decode(_without_non_render_metadata_xml(encoded))
    with zipfile.ZipFile(io.BytesIO(result)) as z:
        assert "Doc_0/Tags/CustomTag.xml" not in z.namelist()
        assert "Doc_0/Tags/Tag_Certificate.xml" not in z.namelist()
        assert "Doc_1/CustomTag/CustomTag.xml" not in z.namelist()
        assert z.read("Doc_0/Tags/Other.xml") == b"other-metadata"
        assert z.read("Doc_0/Pages/Page_0/Content.xml") == b"page-content"
        assert z.read("Doc_0/Signs/Signatures.xml") == b"signature-data"


def test_ofd_without_non_render_metadata_keeps_original_base64():
    source = io.BytesIO()
    with zipfile.ZipFile(source, "w") as z:
        z.writestr("OFD.xml", "<ofd:OFD/>")
    encoded = base64.b64encode(source.getvalue()).decode()
    assert _without_non_render_metadata_xml(encoded) == encoded
