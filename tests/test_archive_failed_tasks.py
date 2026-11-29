import json
from datetime import date
from pathlib import Path

from scripts.archive_failed_tasks import archive_failures

TASK_ID = "12345678-1234-1234-1234-123456789abc"


def _write_log(path: Path) -> None:
    path.write_text(
        "\n".join(
            [
                f"2026-11-16 10:00:00,000 - app.routers.pdf - ERROR - Merge task {TASK_ID} failed: KeyError('/Subtype')",
                "2026-11-16 10:00:00,100 - app.main - WARNING - Request failed request_id=0123456789abcdef method=POST path=/api/v1/pdf/merge status=500",
                "2026-11-15 10:00:00,000 - app.routers.pdf - ERROR - Merge task 00000000-0000-0000-0000-000000000000 failed: old",
            ]
        ),
        encoding="utf-8",
    )


def test_archive_failure_with_original_only(tmp_path):
    log = tmp_path / "api.log"
    _write_log(log)
    temp_root = tmp_path / "temp"
    task_dir = temp_root / TASK_ID
    task_dir.mkdir(parents=True)
    (task_dir / "input_0.pdf").write_bytes(b"original")
    (task_dir / "merged.pdf").write_bytes(b"output")
    (task_dir / "upload_names.txt").write_text("private.pdf", encoding="utf-8")
    archive_root = tmp_path / "archive"

    summary = archive_failures(date(2026, 11, 16), archive_root, temp_root, [log])

    assert summary["request_failure_count"] == 1
    assert summary["task_failure_count"] == 1
    assert summary["archived_task_count"] == 1
    task = summary["tasks"][0]
    assert task["request_id"] == "0123456789abcdef"
    assert task["status"] == 500
    assert task["archived_files"] == [{"name": "input_0.pdf", "size": 8}]
    archived_dir = archive_root / "2026-11-16" / TASK_ID
    assert (archived_dir / "input_0.pdf").read_bytes() == b"original"
    assert not (archived_dir / "merged.pdf").exists()
    assert not (archived_dir / "upload_names.txt").exists()
    saved_summary = json.loads((archive_root / "2026-11-16" / "summary.json").read_text(encoding="utf-8"))
    assert saved_summary["tasks"][0]["endpoint"] == "/api/v1/pdf/merge"

    archive_failures(date(2026, 11, 16), archive_root, temp_root, [log])
    assert list(archived_dir.iterdir()) == [archived_dir / "input_0.pdf"]


def test_prunes_only_expired_date_directories(tmp_path):
    archive_root = tmp_path / "archive"
    (archive_root / "2026-10-01").mkdir(parents=True)
    (archive_root / "2026-11-01").mkdir()
    (archive_root / "notes").mkdir()

    summary = archive_failures(date(2026, 11, 16), archive_root, tmp_path / "temp", [])

    assert summary["pruned_dates"] == ["2026-10-01"]
    assert (archive_root / "2026-11-01").exists()
    assert (archive_root / "notes").exists()


def test_dry_run_does_not_create_archive(tmp_path):
    log = tmp_path / "api.log"
    _write_log(log)
    archive_root = tmp_path / "archive"

    summary = archive_failures(date(2026, 11, 16), archive_root, tmp_path / "temp", [log], dry_run=True)

    assert summary["task_failure_count"] == 1
    assert summary["archived_bytes"] == 0
    assert not archive_root.exists()


def test_excludes_redact_and_visa_originals_even_if_temp_exists(tmp_path):
    redact_task = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    redact_only_log_task = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    merge_task = "cccccccc-cccc-cccc-cccc-cccccccccccc"

    log = tmp_path / "api.log"
    log.write_text(
        "\n".join(
            [
                f"2026-11-16 10:00:00,000 - app.routers.redact - ERROR - redact task {redact_task} failed: err",
                "2026-11-16 10:00:00,100 - app.main - WARNING - Request failed request_id=req1111111111111 method=POST path=/api/v1/redact status=422",
                f"2026-11-16 10:05:00,000 - app.routers.redact - ERROR - redact task {redact_only_log_task} failed: unlinked",
                f"2026-11-16 10:10:00,000 - app.routers.pdf - ERROR - Merge task {merge_task} failed: err",
                "2026-11-16 10:10:00,100 - app.main - WARNING - Request failed request_id=req2222222222222 method=POST path=/api/v1/pdf/merge status=500",
            ]
        ),
        encoding="utf-8",
    )

    temp_root = tmp_path / "temp"
    for tid in (redact_task, redact_only_log_task, merge_task):
        tdir = temp_root / tid
        tdir.mkdir(parents=True)
        (tdir / "input.pdf").write_bytes(b"sensitive-or-normal")

    archive_root = tmp_path / "archive"
    summary = archive_failures(date(2026, 11, 16), archive_root, temp_root, [log])

    assert summary["task_failure_count"] == 3
    assert summary["archived_task_count"] == 1
    assert not (archive_root / "2026-11-16" / redact_task).exists()
    assert not (archive_root / "2026-11-16" / redact_only_log_task).exists()
    assert (archive_root / "2026-11-16" / merge_task / "input.pdf").read_bytes() == b"sensitive-or-normal"

    by_id = {t["task_id"]: t for t in summary["tasks"]}
    assert by_id[redact_task]["archived_files"] == []
    assert by_id[redact_task]["skipped_files"] == [{"reason": "敏感路由已排除原始文件归档"}]
    assert "_sensitive_log" not in by_id[redact_task]
    assert by_id[redact_only_log_task]["archived_files"] == []
    assert by_id[redact_only_log_task]["skipped_files"] == [{"reason": "敏感路由已排除原始文件归档"}]


def test_interleaved_concurrent_failures_match_exact_request_id(tmp_path):
    """并发交错日志：优先按 [request_id=...] 精确关联，不再被 10s 时间窗错配。"""
    t1 = "11111111-1111-1111-1111-111111111111"
    t2 = "22222222-2222-2222-2222-222222222222"
    log = tmp_path / "api.log"
    log.write_text(
        "\n".join(
            [
                f"2026-11-29 10:00:00,100 - app.routers.pdf - ERROR - [request_id=aaaa1111aaaa1111] Merge task {t1} failed: err1",
                f"2026-11-29 10:00:00,200 - app.routers.ocr - ERROR - [request_id=bbbb2222bbbb2222] scan-to-pdf task {t2} failed: err2",
                "2026-11-29 10:00:00,300 - app.main - WARNING - [request_id=aaaa1111aaaa1111] Request failed request_id=aaaa1111aaaa1111 method=POST path=/api/v1/pdf/merge status=500",
                "2026-11-29 10:00:00,400 - app.main - WARNING - [request_id=bbbb2222bbbb2222] Request failed request_id=bbbb2222bbbb2222 method=POST path=/api/v1/ocr/scan-to-pdf status=422",
            ]
        ),
        encoding="utf-8",
    )

    summary = archive_failures(date(2026, 11, 29), tmp_path / "archive", tmp_path / "temp", [log], dry_run=True)
    by_id = {t["task_id"]: t for t in summary["tasks"]}
    assert by_id[t1]["request_id"] == "aaaa1111aaaa1111"
    assert by_id[t1]["endpoint"] == "/api/v1/pdf/merge"
    assert by_id[t2]["request_id"] == "bbbb2222bbbb2222"
    assert by_id[t2]["endpoint"] == "/api/v1/ocr/scan-to-pdf"
    assert "_embedded_request_id" not in by_id[t1]

