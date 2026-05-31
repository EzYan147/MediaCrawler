# -*- coding: utf-8 -*-
"""Export crawled comments into an LLM-friendly dataset.

The crawler stores each platform separately. This tool joins platform content
records with comment records and writes a normalized dataset that can be
uploaded directly for later analysis.
"""

from __future__ import annotations

import argparse
import csv
import json
import io
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill


if sys.stdout and hasattr(sys.stdout, "buffer"):
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
if sys.stderr and hasattr(sys.stderr, "buffer"):
    if sys.stderr.encoding and sys.stderr.encoding.lower() != "utf-8":
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")


SUPPORTED_PLATFORMS = ("xhs", "dy", "ks", "wb")

PLATFORM_DIR_ALIASES: Dict[str, Sequence[str]] = {
    "xhs": ("xhs",),
    "dy": ("dy", "douyin"),
    "ks": ("ks", "kuaishou"),
    "wb": ("wb", "weibo"),
}


@dataclass(frozen=True)
class PlatformSpec:
    name: str
    content_id_fields: Sequence[str]
    comment_content_id_fields: Sequence[str]
    content_url_fields: Sequence[str]
    content_title_fields: Sequence[str]
    content_text_fields: Sequence[str]
    content_time_fields: Sequence[str]
    content_author_id_fields: Sequence[str]
    content_author_name_fields: Sequence[str]
    content_like_fields: Sequence[str]
    content_comment_count_fields: Sequence[str]
    comment_like_fields: Sequence[str]


PLATFORM_SPECS: Dict[str, PlatformSpec] = {
    "xhs": PlatformSpec(
        name="小红书",
        content_id_fields=("note_id",),
        comment_content_id_fields=("note_id",),
        content_url_fields=("note_url",),
        content_title_fields=("title",),
        content_text_fields=("desc", "title"),
        content_time_fields=("time",),
        content_author_id_fields=("user_id",),
        content_author_name_fields=("nickname",),
        content_like_fields=("liked_count",),
        content_comment_count_fields=("comment_count",),
        comment_like_fields=("like_count",),
    ),
    "dy": PlatformSpec(
        name="抖音",
        content_id_fields=("aweme_id",),
        comment_content_id_fields=("aweme_id",),
        content_url_fields=("aweme_url",),
        content_title_fields=("title", "desc"),
        content_text_fields=("desc", "title"),
        content_time_fields=("create_time",),
        content_author_id_fields=("user_id", "sec_uid"),
        content_author_name_fields=("nickname",),
        content_like_fields=("liked_count",),
        content_comment_count_fields=("comment_count",),
        comment_like_fields=("like_count",),
    ),
    "ks": PlatformSpec(
        name="快手",
        content_id_fields=("video_id",),
        comment_content_id_fields=("video_id",),
        content_url_fields=("video_url",),
        content_title_fields=("title",),
        content_text_fields=("desc", "title"),
        content_time_fields=("create_time",),
        content_author_id_fields=("user_id",),
        content_author_name_fields=("nickname",),
        content_like_fields=("liked_count",),
        content_comment_count_fields=(),
        comment_like_fields=("like_count",),
    ),
    "wb": PlatformSpec(
        name="微博",
        content_id_fields=("note_id",),
        comment_content_id_fields=("note_id",),
        content_url_fields=("note_url",),
        content_title_fields=("content",),
        content_text_fields=("content",),
        content_time_fields=("create_date_time", "create_time"),
        content_author_id_fields=("user_id",),
        content_author_name_fields=("nickname",),
        content_like_fields=("liked_count",),
        content_comment_count_fields=("comments_count",),
        comment_like_fields=("comment_like_count", "like_count"),
    ),
}


OUTPUT_FIELDS = [
    "record_id",
    "platform",
    "platform_name",
    "source_keyword",
    "content_id",
    "content_url",
    "content_title",
    "content_text",
    "content_create_time",
    "content_author_id",
    "content_author_name",
    "content_like_count",
    "content_comment_count",
    "comment_id",
    "parent_comment_id",
    "comment_level",
    "comment_content",
    "comment_create_time",
    "comment_create_datetime",
    "comment_author_id",
    "comment_author_name",
    "comment_ip_location",
    "comment_like_count",
    "sub_comment_count",
    "comment_pictures",
    "thread_key",
    "llm_text",
]


def _first_value(item: Dict[str, Any], fields: Sequence[str], default: Any = "") -> Any:
    for field in fields:
        value = item.get(field)
        if value is not None and value != "":
            return value
    return default


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _normalize_id(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if text.lower() in {"none", "null"}:
        return ""
    return text


def _is_root_parent(parent_id: str, comment_id: str) -> bool:
    return parent_id in {"", "0"} or parent_id == comment_id


def _iter_data_files(
    input_dir: Path,
    platform: str,
    item_type: str,
    crawler_type: str,
    date: Optional[str],
) -> Iterable[Path]:
    patterns: List[str] = []
    crawler_prefix = "*" if crawler_type == "all" else crawler_type
    date_part = date if date else "*"
    for ext in ("jsonl", "json", "csv"):
        for platform_dir in PLATFORM_DIR_ALIASES.get(platform, (platform,)):
            patterns.append(f"{platform_dir}/{ext}/{crawler_prefix}_{item_type}_{date_part}.{ext}")

    files: List[Path] = []
    for pattern in patterns:
        files.extend(input_dir.glob(pattern))
    return sorted(set(files))


def _read_jsonl(path: Path) -> Iterable[Dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                yield item


def _read_json(path: Path) -> Iterable[Dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    return []


def _read_csv(path: Path) -> Iterable[Dict[str, Any]]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


def read_records(path: Path) -> List[Dict[str, Any]]:
    if path.suffix == ".jsonl":
        return list(_read_jsonl(path))
    if path.suffix == ".json":
        return list(_read_json(path))
    if path.suffix == ".csv":
        return list(_read_csv(path))
    return []


def load_platform_records(
    input_dir: Path,
    platform: str,
    crawler_type: str,
    date: Optional[str],
) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[str]]:
    content_files = list(_iter_data_files(input_dir, platform, "contents", crawler_type, date))
    comment_files = list(_iter_data_files(input_dir, platform, "comments", crawler_type, date))

    contents: List[Dict[str, Any]] = []
    comments: List[Dict[str, Any]] = []
    for path in content_files:
        contents.extend(read_records(path))
    for path in comment_files:
        comments.extend(read_records(path))

    source_files = [str(path) for path in content_files + comment_files]
    return contents, comments, source_files


def build_content_index(platform: str, contents: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    spec = PLATFORM_SPECS[platform]
    indexed: Dict[str, Dict[str, Any]] = {}
    for item in contents:
        content_id = _normalize_id(_first_value(item, spec.content_id_fields))
        if content_id:
            indexed[content_id] = item
    return indexed


def normalize_comment(
    platform: str,
    comment: Dict[str, Any],
    content: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    spec = PLATFORM_SPECS[platform]
    content = content or {}

    comment_id = _normalize_id(comment.get("comment_id"))
    content_id = _normalize_id(_first_value(comment, spec.comment_content_id_fields))
    if not content_id:
        content_id = _normalize_id(_first_value(content, spec.content_id_fields))
    if not comment_id or not content_id:
        return None

    parent_id = _normalize_id(comment.get("parent_comment_id"))
    comment_level = 1 if _is_root_parent(parent_id, comment_id) else 2
    comment_text = _clean_text(comment.get("content") or comment.get("text"))
    content_title = _clean_text(_first_value(content, spec.content_title_fields))
    content_text = _clean_text(_first_value(content, spec.content_text_fields))

    source_keyword = _clean_text(comment.get("source_keyword") or content.get("source_keyword"))
    record_id = f"{platform}:{content_id}:{comment_id}"
    thread_key = f"{platform}:{content_id}:{parent_id or comment_id}"
    content_url = _clean_text(_first_value(content, spec.content_url_fields))

    llm_text_parts = [
        f"平台: {spec.name}({platform})",
        f"关键词: {source_keyword}",
        f"内容ID: {content_id}",
        f"内容链接: {content_url}",
        f"原文标题: {content_title}",
        f"原文正文: {content_text}",
        f"评论层级: {'一级评论' if comment_level == 1 else '二级评论'}",
        f"父评论ID: {parent_id}",
        f"评论ID: {comment_id}",
        f"评论内容: {comment_text}",
    ]

    return {
        "record_id": record_id,
        "platform": platform,
        "platform_name": spec.name,
        "source_keyword": source_keyword,
        "content_id": content_id,
        "content_url": content_url,
        "content_title": content_title,
        "content_text": content_text,
        "content_create_time": _first_value(content, spec.content_time_fields),
        "content_author_id": _first_value(content, spec.content_author_id_fields),
        "content_author_name": _first_value(content, spec.content_author_name_fields),
        "content_like_count": _first_value(content, spec.content_like_fields),
        "content_comment_count": _first_value(content, spec.content_comment_count_fields),
        "comment_id": comment_id,
        "parent_comment_id": parent_id,
        "comment_level": comment_level,
        "comment_content": comment_text,
        "comment_create_time": comment.get("create_time", ""),
        "comment_create_datetime": comment.get("create_date_time", ""),
        "comment_author_id": comment.get("user_id", ""),
        "comment_author_name": comment.get("nickname", ""),
        "comment_ip_location": comment.get("ip_location", ""),
        "comment_like_count": _first_value(comment, spec.comment_like_fields),
        "sub_comment_count": comment.get("sub_comment_count", ""),
        "comment_pictures": comment.get("pictures", ""),
        "thread_key": thread_key,
        "llm_text": "\n".join(llm_text_parts),
    }


def normalize_dataset(
    input_dir: Path,
    platforms: Sequence[str],
    crawler_type: str = "search",
    date: Optional[str] = None,
    keyword: Optional[str] = None,
) -> tuple[List[Dict[str, Any]], Dict[str, Any]]:
    records_by_id: Dict[str, Dict[str, Any]] = {}
    manifest: Dict[str, Any] = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "input_dir": str(input_dir),
        "crawler_type": crawler_type,
        "date": date,
        "keyword_filter": keyword,
        "source_files": [],
        "platforms": {},
    }

    keyword_filter = _clean_text(keyword)
    for platform in platforms:
        if platform not in PLATFORM_SPECS:
            raise ValueError(f"Unsupported platform: {platform}")

        contents, comments, source_files = load_platform_records(input_dir, platform, crawler_type, date)
        content_index = build_content_index(platform, contents)
        platform_counts = Counter()

        platform_record_ids = set()
        for comment in comments:
            content_id = _normalize_id(_first_value(comment, PLATFORM_SPECS[platform].comment_content_id_fields))
            normalized = normalize_comment(platform, comment, content_index.get(content_id))
            if not normalized:
                continue
            if keyword_filter and normalized["source_keyword"] != keyword_filter:
                continue

            records_by_id[normalized["record_id"]] = normalized
            if normalized["record_id"] not in platform_record_ids:
                platform_record_ids.add(normalized["record_id"])
                platform_counts["comments"] += 1
                platform_counts[f"level_{normalized['comment_level']}"] += 1

        manifest["source_files"].extend(source_files)
        manifest["platforms"][platform] = {
            "content_records": len(contents),
            "comment_records": len(comments),
            "exported_comments": platform_counts["comments"],
            "level_1_comments": platform_counts["level_1"],
            "level_2_comments": platform_counts["level_2"],
        }

    records = sorted(
        records_by_id.values(),
        key=lambda item: (
            item["platform"],
            item["content_id"],
            item["comment_level"],
            item["parent_comment_id"],
            item["comment_id"],
        ),
    )
    manifest["total_comments"] = len(records)
    manifest["total_level_1_comments"] = sum(1 for item in records if item["comment_level"] == 1)
    manifest["total_level_2_comments"] = sum(1 for item in records if item["comment_level"] == 2)
    return records, manifest


def write_jsonl(records: Sequence[Dict[str, Any]], path: Path) -> None:
    with path.open("w", encoding="utf-8") as f:
        for record in records:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")


def write_csv(records: Sequence[Dict[str, Any]], path: Path) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        for record in records:
            writer.writerow({field: record.get(field, "") for field in OUTPUT_FIELDS})


def _record_to_upload_text(record: Dict[str, Any]) -> str:
    return (
        f"[{record['record_id']}]\n"
        f"platform={record['platform_name']}({record['platform']}), "
        f"keyword={record['source_keyword']}, "
        f"content_id={record['content_id']}, "
        f"comment_id={record['comment_id']}, "
        f"comment_level={record['comment_level']}, "
        f"parent_comment_id={record['parent_comment_id']}\n"
        f"content_url: {record['content_url']}\n"
        f"content_title: {record['content_title']}\n"
        f"content_text: {record['content_text']}\n"
        f"comment_author: {record['comment_author_name']}({record['comment_author_id']})\n"
        f"comment_time: {record['comment_create_datetime'] or record['comment_create_time']}\n"
        f"comment_ip_location: {record['comment_ip_location']}\n"
        f"comment_text: {record['comment_content']}\n"
    )


def write_txt_chunks(
    records: Sequence[Dict[str, Any]],
    output_dir: Path,
    dataset_name: str,
    max_chars: int,
    records_per_chunk: int,
) -> List[str]:
    chunk_paths: List[str] = []
    current: List[str] = []
    current_chars = 0
    current_count = 0
    chunk_no = 1

    def flush() -> None:
        nonlocal current, current_chars, current_count, chunk_no
        if not current:
            return
        path = output_dir / f"{dataset_name}_upload_part_{chunk_no:03d}.txt"
        header = (
            f"Dataset: {dataset_name}\n"
            f"Part: {chunk_no:03d}\n"
            "说明: 每段是一条已归一化评论，包含平台、关键词、原帖上下文、评论层级和父评论ID。\n\n"
        )
        path.write_text(header + "\n---\n".join(current), encoding="utf-8")
        chunk_paths.append(str(path))
        current = []
        current_chars = 0
        current_count = 0
        chunk_no += 1

    for record in records:
        text = _record_to_upload_text(record)
        would_exceed_chars = current and current_chars + len(text) > max_chars
        would_exceed_count = current and current_count >= records_per_chunk
        if would_exceed_chars or would_exceed_count:
            flush()
        current.append(text)
        current_chars += len(text)
        current_count += 1
    flush()
    return chunk_paths


def write_txt_file(records: Sequence[Dict[str, Any]], path: Path, dataset_name: str) -> None:
    header = (
        f"Dataset: {dataset_name}\n"
        "说明: 每段是一条已归一化评论，包含平台、关键词、原帖上下文、评论层级和父评论ID。\n\n"
    )
    body = "\n---\n".join(_record_to_upload_text(record) for record in records)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(header + body, encoding="utf-8")


def _safe_sheet_value(value: Any) -> Any:
    if value is None:
        return ""
    text = str(value)
    return text[:32000] if len(text) > 32000 else text


def write_xlsx(
    records: Sequence[Dict[str, Any]],
    manifest: Dict[str, Any],
    path: Path,
    completeness_report: Optional[Dict[str, Any]] = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    overview = workbook.active
    overview.title = "总览"

    title_fill = PatternFill("solid", fgColor="17324D")
    header_fill = PatternFill("solid", fgColor="D9EAF7")
    white_font = Font(color="FFFFFF", bold=True)
    bold_font = Font(bold=True)

    overview["A1"] = "四平台评论采集导出总览"
    overview["A1"].fill = title_fill
    overview["A1"].font = white_font
    overview["A2"] = "生成时间"
    overview["B2"] = manifest.get("created_at", "")
    overview["A3"] = "评论总数"
    overview["B3"] = manifest.get("total_comments", 0)
    overview["A4"] = "一级评论"
    overview["B4"] = manifest.get("total_level_1_comments", 0)
    overview["A5"] = "二级评论"
    overview["B5"] = manifest.get("total_level_2_comments", 0)
    overview.column_dimensions["A"].width = 18
    overview.column_dimensions["B"].width = 28

    platform_sheet = workbook.create_sheet("平台统计")
    platform_sheet.append(["平台", "内容数", "评论原始数", "导出评论数", "一级评论", "二级评论"])
    for cell in platform_sheet[1]:
        cell.fill = header_fill
        cell.font = bold_font
    for platform, stats in manifest.get("platforms", {}).items():
        platform_sheet.append([
            platform,
            stats.get("content_records", 0),
            stats.get("comment_records", 0),
            stats.get("exported_comments", 0),
            stats.get("level_1_comments", 0),
            stats.get("level_2_comments", 0),
        ])

    comments_sheet = workbook.create_sheet("评论明细")
    comments_sheet.append(OUTPUT_FIELDS)
    for cell in comments_sheet[1]:
        cell.fill = header_fill
        cell.font = bold_font
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for record in records:
        comments_sheet.append([_safe_sheet_value(record.get(field, "")) for field in OUTPUT_FIELDS])
    comments_sheet.freeze_panes = "A2"

    completeness = completeness_report or {}
    completeness_sheet = workbook.create_sheet("完整性报告")
    completeness_sheet.append([
        "平台",
        "内容ID",
        "标题",
        "声明评论数",
        "已抓评论数",
        "一级评论",
        "二级评论",
        "状态",
        "缺口",
    ])
    for cell in completeness_sheet[1]:
        cell.fill = header_fill
        cell.font = bold_font
    for post in completeness.get("posts", []):
        completeness_sheet.append([
            post.get("platform", ""),
            post.get("content_id", ""),
            _safe_sheet_value(post.get("content_title", "")),
            post.get("declared_comment_count", ""),
            post.get("saved_total_comments", 0),
            post.get("saved_level_1_comments", 0),
            post.get("saved_level_2_comments", 0),
            post.get("status", ""),
            post.get("comment_gap", ""),
        ])

    for sheet in workbook.worksheets:
        for column_cells in sheet.columns:
            column_letter = column_cells[0].column_letter
            max_width = min(
                60,
                max(len(str(cell.value or "")) for cell in column_cells[:200]) + 2,
            )
            sheet.column_dimensions[column_letter].width = max(10, max_width)
        for row in sheet.iter_rows():
            for cell in row:
                cell.alignment = Alignment(wrap_text=True, vertical="top")

    workbook.save(path)


def export_dataset(
    records: Sequence[Dict[str, Any]],
    manifest: Dict[str, Any],
    output_dir: Path,
    dataset_name: str,
    max_chars: int = 120_000,
    records_per_chunk: int = 200,
    *,
    write_excel: bool = False,
    write_single_txt: bool = False,
    completeness_report: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = output_dir / f"{dataset_name}_comments.jsonl"
    csv_path = output_dir / f"{dataset_name}_comments.csv"
    manifest_path = output_dir / f"{dataset_name}_manifest.json"
    xlsx_path = output_dir / f"{dataset_name}_comments.xlsx"
    single_txt_path = output_dir / f"{dataset_name}_comments_for_llm.txt"

    write_jsonl(records, jsonl_path)
    write_csv(records, csv_path)
    chunk_paths = write_txt_chunks(records, output_dir, dataset_name, max_chars, records_per_chunk)
    if write_single_txt:
        write_txt_file(records, single_txt_path, dataset_name)
    if write_excel:
        write_xlsx(records, manifest, xlsx_path, completeness_report=completeness_report)

    manifest = dict(manifest)
    manifest["outputs"] = {
        "jsonl": str(jsonl_path),
        "csv": str(csv_path),
        "txt_chunks": chunk_paths,
    }
    if write_single_txt:
        manifest["outputs"]["single_txt"] = str(single_txt_path)
    if write_excel:
        manifest["outputs"]["xlsx"] = str(xlsx_path)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    outputs = {
        "jsonl": str(jsonl_path),
        "csv": str(csv_path),
        "manifest": str(manifest_path),
        "txt_chunks": ",".join(chunk_paths),
    }
    if write_single_txt:
        outputs["single_txt"] = str(single_txt_path)
    if write_excel:
        outputs["xlsx"] = str(xlsx_path)
    return outputs


def parse_platforms(value: str) -> List[str]:
    platforms = [item.strip() for item in value.split(",") if item.strip()]
    unknown = [item for item in platforms if item not in SUPPORTED_PLATFORMS]
    if unknown:
        raise argparse.ArgumentTypeError(f"Unsupported platform(s): {', '.join(unknown)}")
    return platforms


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Export MediaCrawler comments for LLM upload.")
    parser.add_argument("--input-dir", default="data", help="Crawler data directory.")
    parser.add_argument("--output-dir", default="data/llm_exports", help="Directory for exported files.")
    parser.add_argument("--dataset-name", default="", help="Output file prefix. Defaults to keyword/date timestamp.")
    parser.add_argument("--platforms", type=parse_platforms, default=list(SUPPORTED_PLATFORMS), help="Comma-separated platforms: xhs,dy,ks,wb.")
    parser.add_argument("--crawler-type", default="search", help="Crawler type file prefix, or 'all'.")
    parser.add_argument("--date", default=None, help="Optional source file date, e.g. 2026-05-29.")
    parser.add_argument("--keyword", default=None, help="Optional exact source_keyword filter, e.g. 重庆东站.")
    parser.add_argument("--max-chars-per-chunk", type=int, default=120_000, help="Approximate max characters per TXT upload chunk.")
    parser.add_argument("--records-per-chunk", type=int, default=200, help="Max records per TXT upload chunk.")
    parser.add_argument("--excel", action="store_true", help="Also write an Excel workbook.")
    parser.add_argument("--single-txt", action="store_true", help="Also write one complete TXT upload file.")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    input_dir = Path(args.input_dir)
    output_dir = Path(args.output_dir)
    dataset_name = args.dataset_name
    if not dataset_name:
        stem = _clean_text(args.keyword) or args.date or datetime.now().strftime("%Y%m%d_%H%M%S")
        stem = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", stem)
        dataset_name = f"{stem}_llm"

    records, manifest = normalize_dataset(
        input_dir=input_dir,
        platforms=args.platforms,
        crawler_type=args.crawler_type,
        date=args.date,
        keyword=args.keyword,
    )
    outputs = export_dataset(
        records=records,
        manifest=manifest,
        output_dir=output_dir,
        dataset_name=dataset_name,
        max_chars=args.max_chars_per_chunk,
        records_per_chunk=args.records_per_chunk,
        write_excel=args.excel,
        write_single_txt=args.single_txt,
    )

    counts_by_platform = defaultdict(int)
    for record in records:
        counts_by_platform[record["platform"]] += 1

    print(f"Exported {len(records)} comments")
    print(f"By platform: {dict(counts_by_platform)}")
    print(f"JSONL: {outputs['jsonl']}")
    print(f"CSV: {outputs['csv']}")
    print(f"Manifest: {outputs['manifest']}")
    if outputs["txt_chunks"]:
        print(f"TXT chunks: {outputs['txt_chunks']}")
    if outputs.get("single_txt"):
        print(f"Single TXT: {outputs['single_txt']}")
    if outputs.get("xlsx"):
        print(f"Excel: {outputs['xlsx']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
