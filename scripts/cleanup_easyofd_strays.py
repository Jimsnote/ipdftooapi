#!/usr/bin/env python3
"""easyofd 历史根目录残留清理（P0 止血脚本，默认 dry-run）。

严格匹配 `{pid}_{uuid4/1}.ofd` 及对应解压目录（不递归、不跟随符号链接、
跳过活跃窗口内条目、受每次上限约束），防止宽泛通配符误删业务文件。

用法：
  python scripts/cleanup_easyofd_strays.py                  # dry-run（默认 apps/api）
  python scripts/cleanup_easyofd_strays.py --execute        # 真删
  python scripts/cleanup_easyofd_strays.py --min-age-minutes 60 --max-items 500
"""
import argparse
import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Optional

STRAY_PATTERN = re.compile(
    r"^\d+_[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(\.ofd)?$"
)


def cleanup_strays(
    target_dir: Path,
    *,
    min_age_minutes: float = 60.0,
    max_items: int = 500,
    execute: bool = False,
    now: Optional[float] = None,
) -> dict:
    """扫描并清理 target_dir 顶层符合 easyofd 临时命名规范的历史残留。"""
    if min_age_minutes < 0:
        raise ValueError("min_age_minutes 必须 >= 0")
    if max_items < 1:
        raise ValueError("max_items 必须 >= 1")

    resolved_dir = Path(target_dir).resolve()
    current_ts = time.time() if now is None else now
    cutoff_ts = current_ts - min_age_minutes * 60.0

    candidates = []
    skipped = []

    if not resolved_dir.is_dir():
        return {
            "target_dir": str(resolved_dir),
            "executed": False,
            "min_age_minutes": min_age_minutes,
            "max_items": max_items,
            "matched_total": 0,
            "selected_count": 0,
            "deleted_files": 0,
            "deleted_dirs": 0,
            "skipped": [{"reason": "目标目录不存在"}],
            "truncated": False,
            "items": [],
        }

    with os.scandir(resolved_dir) as entries:
        sorted_entries = sorted(entries, key=lambda e: e.name)

    for entry in sorted_entries:
        if not STRAY_PATTERN.match(entry.name):
            continue
        if entry.is_symlink():
            skipped.append({"name": entry.name, "reason": "跳过符号链接"})
            continue
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError as e:
            skipped.append({"name": entry.name, "reason": f"stat 失败: {e}"})
            continue
        if st.st_mtime > cutoff_ts:
            skipped.append({"name": entry.name, "reason": "处于活跃时间保护窗口内"})
            continue
        kind = "dir" if entry.is_dir(follow_symlinks=False) else "file"
        candidates.append((entry.name, Path(entry.path), kind))

    truncated = len(candidates) > max_items
    selected = candidates[:max_items]

    deleted_files = 0
    deleted_dirs = 0
    items = []

    for name, path, kind in selected:
        item_record = {"name": name, "kind": kind, "deleted": False}
        if execute:
            try:
                if kind == "dir":
                    shutil.rmtree(path)
                    deleted_dirs += 1
                else:
                    os.remove(path)
                    deleted_files += 1
                item_record["deleted"] = True
            except OSError as e:
                skipped.append({"name": name, "reason": f"删除失败: {e}"})
        items.append(item_record)

    return {
        "target_dir": str(resolved_dir),
        "executed": execute,
        "min_age_minutes": min_age_minutes,
        "max_items": max_items,
        "matched_total": len(candidates),
        "selected_count": len(selected),
        "deleted_files": deleted_files,
        "deleted_dirs": deleted_dirs,
        "skipped": skipped,
        "truncated": truncated,
        "items": items,
    }


def main() -> int:
    default_dir = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="清理 easyofd 历史根目录残留（默认 dry-run）")
    parser.add_argument("--target-dir", type=Path, default=default_dir)
    parser.add_argument("--min-age-minutes", type=float, default=60.0)
    parser.add_argument("--max-items", type=int, default=500)
    parser.add_argument("--execute", action="store_true", help="真正执行删除（默认 dry-run）")
    args = parser.parse_args()

    if args.min_age_minutes < 0:
        parser.error("--min-age-minutes 必须 >= 0")
    if args.max_items < 1:
        parser.error("--max-items 必须 >= 1")

    stats = cleanup_strays(
        args.target_dir,
        min_age_minutes=args.min_age_minutes,
        max_items=args.max_items,
        execute=args.execute,
    )
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
