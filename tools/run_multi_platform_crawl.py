# -*- coding: utf-8 -*-
"""Run the same crawl task across multiple platforms."""

from __future__ import annotations

import argparse
import asyncio
import io
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Sequence

from tools.export_llm_dataset import export_dataset, normalize_dataset, parse_platforms


PLATFORM_CDP_PORT_OFFSETS = {
    "xhs": 0,
    "dy": 1,
    "ks": 2,
    "wb": 3,
}
SENSITIVE_COMMAND_FLAGS = {"--cookies"}


if sys.stdout and hasattr(sys.stdout, "buffer"):
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
if sys.stderr and hasattr(sys.stderr, "buffer"):
    if sys.stderr.encoding and sys.stderr.encoding.lower() != "utf-8":
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")


def _bool_text(value: bool) -> str:
    return "true" if value else "false"


def platform_cdp_debug_port(base_port: int, platform: str) -> int:
    return base_port + PLATFORM_CDP_PORT_OFFSETS.get(platform, 0)


def build_crawl_command(args: argparse.Namespace, platform: str) -> List[str]:
    cdp_debug_port = platform_cdp_debug_port(args.cdp_debug_port, platform)
    command = [
        sys.executable,
        "main.py",
        "--platform",
        platform,
        "--lt",
        args.login_type,
        "--type",
        args.crawler_type,
        "--save_data_option",
        args.save_data_option,
        "--keywords",
        args.keywords,
        "--get_comment",
        _bool_text(args.get_comment),
        "--get_sub_comment",
        _bool_text(args.get_sub_comment),
        "--headless",
        _bool_text(args.headless),
        "--enable_cdp_mode",
        _bool_text(args.enable_cdp_mode),
        "--cdp_debug_port",
        str(cdp_debug_port),
        "--max_notes_count",
        str(args.max_notes_count),
        "--max_comments_count_singlenotes",
        str(args.max_comments_count),
        "--max_concurrency_num",
        str(args.platform_inner_concurrency),
    ]
    if args.start_page != 1:
        command.extend(["--start", str(args.start_page)])
    if args.save_data_path:
        command.extend(["--save_data_path", args.save_data_path])
    if args.cookies:
        command.extend(["--cookies", args.cookies])
    return command


def sanitize_command(command: Sequence[str]) -> List[str]:
    sanitized: List[str] = []
    redact_next = False
    for item in command:
        if redact_next:
            sanitized.append("<redacted>")
            redact_next = False
            continue
        matched_inline_flag = next(
            (flag for flag in SENSITIVE_COMMAND_FLAGS if item.startswith(f"{flag}=")),
            "",
        )
        if matched_inline_flag:
            sanitized.append(f"{matched_inline_flag}=<redacted>")
            continue
        sanitized.append(item)
        if item in SENSITIVE_COMMAND_FLAGS:
            redact_next = True
    return sanitized


async def _pipe_output(platform: str, stream: asyncio.StreamReader) -> None:
    while True:
        line = await stream.readline()
        if not line:
            break
        text = line.decode("utf-8", errors="replace").rstrip()
        if text:
            print(f"[{platform}] {text}")


async def run_platform(args: argparse.Namespace, platform: str, semaphore: asyncio.Semaphore) -> int:
    async with semaphore:
        command = build_crawl_command(args, platform)
        print(f"[{platform}] starting: {' '.join(sanitize_command(command))}")
        process = await asyncio.create_subprocess_exec(
            *command,
            cwd=str(Path.cwd()),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        assert process.stdout is not None
        await _pipe_output(platform, process.stdout)
        return_code = await process.wait()
        print(f"[{platform}] exited with code {return_code}")
        return return_code


def _default_dataset_name(keyword: str) -> str:
    stem = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", keyword.strip()) or "mediacrawler"
    return f"{stem}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"


async def run(args: argparse.Namespace) -> int:
    semaphore = asyncio.Semaphore(args.parallel)
    tasks = [run_platform(args, platform, semaphore) for platform in args.platforms]
    results = await asyncio.gather(*tasks)
    failed = {
        platform: code
        for platform, code in zip(args.platforms, results)
        if code != 0
    }

    if failed:
        print(f"Some platforms failed: {failed}")
        return 1

    if args.export:
        dataset_name = args.dataset_name or _default_dataset_name(args.keywords.split(",")[0])
        records, manifest = normalize_dataset(
            input_dir=Path(args.save_data_path or "data"),
            platforms=args.platforms,
            crawler_type=args.crawler_type,
            date=args.export_date,
            keyword=args.export_keyword or args.keywords.split(",")[0],
        )
        outputs = export_dataset(
            records=records,
            manifest=manifest,
            output_dir=Path(args.export_output_dir),
            dataset_name=dataset_name,
            max_chars=args.max_chars_per_chunk,
            records_per_chunk=args.records_per_chunk,
        )
        print(f"Exported {len(records)} comments for LLM upload")
        print(f"JSONL: {outputs['jsonl']}")
        print(f"CSV: {outputs['csv']}")
        print(f"Manifest: {outputs['manifest']}")
        if outputs["txt_chunks"]:
            print(f"TXT chunks: {outputs['txt_chunks']}")

    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run MediaCrawler on multiple platforms.")
    parser.add_argument("--platforms", type=parse_platforms, default=["xhs", "dy", "ks", "wb"], help="Comma-separated platforms: xhs,dy,ks,wb.")
    parser.add_argument("--keywords", required=True, help="Search keyword(s), comma-separated.")
    parser.add_argument("--login-type", default="qrcode", choices=["qrcode", "phone", "cookie"])
    parser.add_argument("--crawler-type", default="search", choices=["search", "detail", "creator"])
    parser.add_argument("--save_data_option", default="jsonl", choices=["csv", "db", "json", "jsonl", "sqlite", "mongodb", "excel", "postgres"])
    parser.add_argument("--save_data_path", default="", help="Optional crawler output base path.")
    parser.add_argument("--cookies", default="", help="Optional shared cookie string.")
    parser.add_argument("--start-page", type=int, default=1)
    parser.add_argument("--max-notes-count", type=int, default=9999)
    parser.add_argument("--max-comments-count", type=int, default=100000)
    parser.add_argument("--platform-inner-concurrency", type=int, default=1, help="Per-platform crawler concurrency.")
    parser.add_argument("--parallel", type=int, default=4, help="How many platform processes to run at once.")
    parser.add_argument("--get-comment", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--get-sub-comment", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--headless", action=argparse.BooleanOptionalAction, default=False)
    parser.add_argument("--enable-cdp-mode", action=argparse.BooleanOptionalAction, default=False, help="Use local Chrome/Edge through CDP.")
    parser.add_argument("--cdp-debug-port", type=int, default=9222, help="Base CDP port. Each platform gets a deterministic offset.")
    parser.add_argument("--export", action="store_true", help="Export a unified LLM dataset after all crawlers finish.")
    parser.add_argument("--dataset-name", default="", help="Export file prefix when --export is set.")
    parser.add_argument("--export-keyword", default="", help="Exact source_keyword filter for export. Defaults to first keyword.")
    parser.add_argument("--export-date", default=None, help="Optional date filter for export files, e.g. 2026-05-29.")
    parser.add_argument("--export-output-dir", default="data/llm_exports")
    parser.add_argument("--max-chars-per-chunk", type=int, default=120000)
    parser.add_argument("--records-per-chunk", type=int, default=200)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    args.parallel = max(1, min(args.parallel, len(args.platforms)))
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
