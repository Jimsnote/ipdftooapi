"""PDF 涂黑/脱敏（真删除）路由。

API 契约见 docs/2026-09-14_231000-redact-pdf-true-redaction-design.md §3.7：
- POST /api/v1/redact        → 200 application/pdf + X-Redact-Report（base64url）
- POST /api/v1/redact/locate → 200 JSON {matches, total}（只计数不回显原文）

隐私与并发约束（P0 修复）：
- 上传与处理全程内存流式限额，绝不落盘 input.pdf / redacted.pdf；
- 同步 IO 与 CPU 密集脱敏通过 run_in_threadpool 卸载，不阻塞事件循环。
"""
import json
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from app.config import settings
from app.core.exceptions import FileTooLargeError, PDFProcessingError
from app.core.file_security import CHUNK_SIZE, validate_extension, validate_file_header
from app.core.logger import get_logger
from app.models.schemas import RedactLocateResponse
from app.services import redactor

router = APIRouter()
logger = get_logger(__name__)

PDF_EXTENSIONS = (".pdf",)


def _parse_json_form(raw: str, field: str, default):
    try:
        value = json.loads(raw) if raw and raw.strip() else default
    except json.JSONDecodeError:
        raise PDFProcessingError(f"{field} 参数格式无效")
    return value


def _read_redact_upload(file: UploadFile) -> bytes:
    """在内存中校验并流式限额读取 PDF，全程不写磁盘。"""
    suffix = validate_extension(file.filename, PDF_EXTENSIONS)
    max_size = settings.REDACT_MAX_SIZE
    if file.size and file.size > max_size:
        raise FileTooLargeError(max_size)
    validate_file_header(file, suffix)

    chunks = []
    total = 0
    try:
        while True:
            chunk = file.file.read(CHUNK_SIZE)
            if not chunk:
                break
            total += len(chunk)
            if total > max_size:
                raise FileTooLargeError(max_size)
            chunks.append(chunk)
    finally:
        file.file.seek(0)
    return b"".join(chunks)


def _build_content_disposition(filename: str | None) -> str:
    """构造安全的 RFC 5987 Content-Disposition 头，防止换行/引号注入。"""
    raw_stem = Path(filename or "redacted").stem
    cleaned = "".join(
        ch for ch in raw_stem if ch.isprintable() and ch not in '\r\n"/\\'
    ).strip()
    stem = cleaned[:80] or "redacted"
    encoded_name = quote(f"{stem}-已涂黑.pdf", safe="")
    return f"attachment; filename*=utf-8''{encoded_name}"


@router.post("", summary="PDF 涂黑/脱敏（真删除），返回处理后的 PDF 流")
async def redact_pdf(
    file: UploadFile = File(...),
    mode: str = Form(...),
    rects: str = Form("[]"),
    keywords: str = Form("{}"),
    options: str = Form("{}"),
):
    if mode not in ("rects", "keywords"):
        raise PDFProcessingError("mode 必须为 rects 或 keywords")
    rects_list = redactor.parse_rects(_parse_json_form(rects, "rects", []))
    keywords_obj = redactor.parse_keywords(_parse_json_form(keywords, "keywords", {}))
    options_obj = _parse_json_form(options, "options", {})
    if mode == "rects" and not rects_list:
        raise PDFProcessingError("请至少框选一个涂黑区域")
    if mode == "keywords" and not (
        keywords_obj["presets"] or keywords_obj["custom"]
    ):
        raise PDFProcessingError("请至少选择一个预设或输入一个自定义关键词")

    pdf_data = await run_in_threadpool(_read_redact_upload, file)

    try:
        out_bytes, report = await run_in_threadpool(
            redactor.redact,
            pdf_data,
            mode,
            rects_list,
            keywords_obj,
            deep_clean=bool(options_obj.get("deepClean", False)),
        )
    except PDFProcessingError:
        raise
    except Exception as e:  # 未知异常统一 422 文案，不泄露内部细节
        logger.error("redact failed: %s", type(e).__name__)
        raise PDFProcessingError("涂黑处理失败，请重试或更换文件")

    report_header = redactor.encode_report(report)
    headers = {"Content-Disposition": _build_content_disposition(file.filename)}
    if report_header:
        headers["X-Redact-Report"] = report_header

    logger.info("redact completed (%d bytes)", len(out_bytes))
    return Response(
        content=out_bytes,
        media_type="application/pdf",
        headers=headers,
    )


@router.post("/locate", summary="关键词定位（只返回计数与页码分布，不返回原文）")
async def redact_locate(
    file: UploadFile = File(...),
    keywords: str = Form("{}"),
):
    keywords_obj = redactor.parse_keywords(_parse_json_form(keywords, "keywords", {}))
    if not (keywords_obj["presets"] or keywords_obj["custom"]):
        raise PDFProcessingError("请至少选择一个预设或输入一个自定义关键词")

    pdf_data = await run_in_threadpool(_read_redact_upload, file)
    result = await run_in_threadpool(
        redactor.locate, pdf_data, "keywords", [], keywords_obj
    )
    logger.info("redact locate completed: total=%d", result["total"])
    return RedactLocateResponse(**result)
