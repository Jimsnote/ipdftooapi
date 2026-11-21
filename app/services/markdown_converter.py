import os
import re
import xml.etree.ElementTree as ET
import zipfile
from markitdown import MarkItDown

from app.core.logger import get_logger

logger = get_logger(__name__)


def _extract_pptx_text(input_path: str) -> str:
    with zipfile.ZipFile(input_path) as package:
        slide_names = [name for name in package.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)]
        slide_names.sort(key=lambda name: int(re.search(r"\d+", os.path.basename(name)).group()))
        slides = []
        for index, name in enumerate(slide_names, start=1):
            root = ET.fromstring(package.read(name))
            paragraphs = []
            for paragraph in root.iter("{http://schemas.openxmlformats.org/drawingml/2006/main}p"):
                text = "".join(
                    node.text or ""
                    for node in paragraph.iter("{http://schemas.openxmlformats.org/drawingml/2006/main}t")
                ).strip()
                if text:
                    paragraphs.append(text)
            if paragraphs:
                slides.append(f"## 第 {index} 页\n\n" + "\n\n".join(paragraphs))
    if not slides:
        raise ValueError("PPTX 未包含可提取的文本")
    return "\n\n".join(slides)


class OfficeToMarkdownConverter:
    """使用微软 MarkItDown 将 Office 文档转换为 Markdown。"""

    def __init__(self):
        self.md = MarkItDown()

    def convert(self, input_path: str, output_path: str) -> dict:
        """
        将 Office 文档转换为 Markdown 文件。

        Args:
            input_path: 输入文件路径（.docx/.pptx/.xlsx 等）
            output_path: 输出 .md 文件路径

        Returns:
            {"char_count": int}
        """
        try:
            result = self.md.convert(input_path)
            text_content = result.text_content or ""
        except Exception as e:
            if "Shape instance of unrecognized shape type" not in str(e):
                logger.error(f"MarkItDown conversion failed for {input_path}: {e}")
                raise
            logger.warning(f"MarkItDown 遇到未识别形状，改用 OOXML 文本提取: {input_path}")
            text_content = _extract_pptx_text(input_path)

        with open(output_path, "w", encoding="utf-8") as f:
            f.write(text_content)

        char_count = len(text_content)
        logger.info(f"MarkItDown converted {input_path} -> {output_path}, {char_count} chars")
        return {"char_count": char_count}
