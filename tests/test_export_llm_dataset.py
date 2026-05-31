import json
import asyncio
from pathlib import Path
from argparse import Namespace

import pytest

from tools.export_llm_dataset import export_dataset, normalize_dataset
from tools import station_crawl
from tools.station_crawl import build_completeness_report, export_from_input
from tools.run_multi_platform_crawl import build_crawl_command


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def test_normalize_dataset_joins_content_and_comment_context(tmp_path):
    data_dir = tmp_path / "data"
    write_jsonl(
        data_dir / "xhs" / "jsonl" / "search_contents_2026-05-29.jsonl",
        [
            {
                "note_id": "note-1",
                "title": "Station title",
                "desc": "Station body",
                "note_url": "https://example.test/note-1",
                "source_keyword": "station",
                "nickname": "author",
                "comment_count": "2",
            }
        ],
    )
    write_jsonl(
        data_dir / "xhs" / "jsonl" / "search_comments_2026-05-29.jsonl",
        [
            {
                "comment_id": "comment-1",
                "note_id": "note-1",
                "content": "Root comment",
                "parent_comment_id": "0",
                "nickname": "reader",
            },
            {
                "comment_id": "comment-2",
                "note_id": "note-1",
                "content": "Reply comment",
                "parent_comment_id": "comment-1",
                "nickname": "reader2",
            },
        ],
    )

    records, manifest = normalize_dataset(
        input_dir=data_dir,
        platforms=["xhs"],
        crawler_type="search",
        date="2026-05-29",
        keyword="station",
    )

    assert len(records) == 2
    assert records[0]["platform_name"] == "小红书"
    assert records[0]["content_title"] == "Station title"
    assert records[0]["comment_level"] == 1
    assert records[1]["comment_level"] == 2
    assert records[1]["parent_comment_id"] == "comment-1"
    assert manifest["total_level_2_comments"] == 1


def test_export_dataset_writes_upload_files(tmp_path):
    records = [
        {
            "record_id": "xhs:note-1:comment-1",
            "platform": "xhs",
            "platform_name": "小红书",
            "source_keyword": "station",
            "content_id": "note-1",
            "content_url": "https://example.test/note-1",
            "content_title": "Station title",
            "content_text": "Station body",
            "content_create_time": "",
            "content_author_id": "",
            "content_author_name": "",
            "content_like_count": "",
            "content_comment_count": "",
            "comment_id": "comment-1",
            "parent_comment_id": "",
            "comment_level": 1,
            "comment_content": "Root comment",
            "comment_create_time": "",
            "comment_create_datetime": "",
            "comment_author_id": "",
            "comment_author_name": "reader",
            "comment_ip_location": "",
            "comment_like_count": "",
            "sub_comment_count": "",
            "comment_pictures": "",
            "thread_key": "xhs:note-1:comment-1",
            "llm_text": "comment text",
        }
    ]

    outputs = export_dataset(
        records=records,
        manifest={"total_comments": 1},
        output_dir=tmp_path / "exports",
        dataset_name="station_llm",
        max_chars=1000,
        records_per_chunk=1,
    )

    assert Path(outputs["jsonl"]).exists()
    assert Path(outputs["csv"]).exists()
    assert Path(outputs["manifest"]).exists()
    assert "upload_part_001.txt" in outputs["txt_chunks"]


def test_export_dataset_writes_excel_and_single_txt(tmp_path):
    records = [
        {
            "record_id": "xhs:note-1:comment-1",
            "platform": "xhs",
            "platform_name": "小红书",
            "source_keyword": "station",
            "content_id": "note-1",
            "content_url": "https://example.test/note-1",
            "content_title": "Station title",
            "content_text": "Station body",
            "content_create_time": "",
            "content_author_id": "",
            "content_author_name": "",
            "content_like_count": "",
            "content_comment_count": "1",
            "comment_id": "comment-1",
            "parent_comment_id": "",
            "comment_level": 1,
            "comment_content": "Root comment",
            "comment_create_time": "",
            "comment_create_datetime": "",
            "comment_author_id": "",
            "comment_author_name": "reader",
            "comment_ip_location": "",
            "comment_like_count": "",
            "sub_comment_count": "",
            "comment_pictures": "",
            "thread_key": "xhs:note-1:comment-1",
            "llm_text": "comment text",
        }
    ]

    outputs = export_dataset(
        records=records,
        manifest={"total_comments": 1, "platforms": {"xhs": {"exported_comments": 1}}},
        output_dir=tmp_path / "exports",
        dataset_name="station_llm",
        max_chars=1000,
        records_per_chunk=1,
        write_excel=True,
        write_single_txt=True,
        completeness_report={"posts": []},
    )

    assert Path(outputs["single_txt"]).exists()
    assert Path(outputs["xlsx"]).exists()


def test_multi_platform_command_passes_crawl_limits():
    args = Namespace(
        login_type="qrcode",
        crawler_type="search",
        save_data_option="jsonl",
        keywords="station",
        get_comment=True,
        get_sub_comment=True,
        headless=False,
        enable_cdp_mode=True,
        max_notes_count=9999,
        max_comments_count=100000,
        platform_inner_concurrency=1,
        start_page=1,
        save_data_path="",
        cookies="",
        cdp_debug_port=9222,
    )

    command = build_crawl_command(args, "xhs")

    assert "--platform" in command
    assert "xhs" in command
    assert "--max_notes_count" in command
    assert "9999" in command
    assert "--max_comments_count_singlenotes" in command
    assert "100000" in command
    assert "--enable_cdp_mode" in command
    assert "true" in command
    assert "--cdp_debug_port" in command


def test_station_crawl_command_assigns_platform_cdp_ports(tmp_path):
    args = Namespace(
        station="station",
        login_type="qrcode",
        weibo_login_type="phone",
        get_comment=True,
        get_sub_comment=True,
        max_notes_count=9999,
        max_comments_count=100000,
        platform_inner_concurrency=1,
        headless=False,
        enable_cdp_mode=True,
        cdp_debug_port=9222,
        cookies="",
    )

    dy_command = station_crawl.build_crawl_command(args, "dy", tmp_path)
    wb_command = station_crawl.build_crawl_command(args, "wb", tmp_path)

    assert dy_command[dy_command.index("--cdp_debug_port") + 1] == "9223"
    assert wb_command[wb_command.index("--cdp_debug_port") + 1] == "9225"
    assert wb_command[wb_command.index("--lt") + 1] == "phone"


def test_station_crawl_run_parser_defaults_to_four_parallel_platforms():
    args = station_crawl.build_parser().parse_args(["run", "--station", "station"])

    assert args.platforms == ["xhs", "dy", "ks", "wb"]
    assert args.parallel == 4
    assert station_crawl.effective_parallel(args.platforms, args.parallel) == 4


@pytest.mark.asyncio
async def test_station_crawl_run_starts_four_platforms_concurrently(tmp_path, monkeypatch):
    monkeypatch.setattr(station_crawl, "RUNS_DIR", tmp_path / "runs")
    active = 0
    max_active = 0

    async def fake_run_platform(args, platform, task_dir, semaphore):
        nonlocal active, max_active
        async with semaphore:
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.01)
            active -= 1
        return 0

    monkeypatch.setattr(station_crawl, "run_platform", fake_run_platform)
    args = station_crawl.build_parser().parse_args([
        "run",
        "--station",
        "station",
        "--run-id",
        "parallel_test",
    ])

    result = await station_crawl.run_task(args)

    assert result == 0
    assert max_active == 4


def test_normalize_dataset_reads_full_platform_directory_alias(tmp_path):
    data_dir = tmp_path / "data"
    write_jsonl(
        data_dir / "douyin" / "jsonl" / "search_contents_2026-05-29.jsonl",
        [
            {
                "aweme_id": "aweme-1",
                "title": "Station video",
                "desc": "Station body",
                "source_keyword": "station",
            }
        ],
    )
    write_jsonl(
        data_dir / "douyin" / "jsonl" / "search_comments_2026-05-29.jsonl",
        [
            {
                "comment_id": "comment-1",
                "aweme_id": "aweme-1",
                "content": "Douyin comment",
                "parent_comment_id": "0",
            }
        ],
    )

    records, manifest = normalize_dataset(
        input_dir=data_dir,
        platforms=["dy"],
        crawler_type="search",
        date="2026-05-29",
        keyword="station",
    )

    assert len(records) == 1
    assert records[0]["platform"] == "dy"
    assert manifest["platforms"]["dy"]["exported_comments"] == 1


def test_completeness_report_marks_partial_posts(tmp_path):
    data_dir = tmp_path / "data"
    write_jsonl(
        data_dir / "xhs" / "jsonl" / "search_contents_2026-05-29.jsonl",
        [
            {
                "note_id": "note-1",
                "title": "Station title",
                "source_keyword": "station",
                "comment_count": "3",
            }
        ],
    )
    write_jsonl(
        data_dir / "xhs" / "jsonl" / "search_comments_2026-05-29.jsonl",
        [
            {
                "comment_id": "comment-1",
                "note_id": "note-1",
                "content": "Only one comment",
                "parent_comment_id": "0",
            }
        ],
    )

    report = build_completeness_report(
        input_dir=data_dir,
        platforms=["xhs"],
        station="station",
        date="2026-05-29",
    )

    assert report["posts"][0]["status"] == "partial"
    assert report["posts"][0]["comment_gap"] == 2


def test_station_export_writes_standard_outputs(tmp_path):
    task_dir = tmp_path / "runs" / "station_run"
    raw_dir = task_dir / "raw"
    write_jsonl(
        raw_dir / "xhs" / "jsonl" / "search_contents_2026-05-29.jsonl",
        [
            {
                "note_id": "note-1",
                "title": "Station title",
                "source_keyword": "station",
                "comment_count": "1",
            }
        ],
    )
    write_jsonl(
        raw_dir / "xhs" / "jsonl" / "search_comments_2026-05-29.jsonl",
        [
            {
                "comment_id": "comment-1",
                "note_id": "note-1",
                "content": "Only one comment",
                "parent_comment_id": "0",
            }
        ],
    )

    outputs = export_from_input(
        task_dir=task_dir,
        input_root=raw_dir,
        station="station",
        platforms=["xhs"],
        date="2026-05-29",
    )

    output_dir = Path(outputs["output_dir"])
    assert (output_dir / "comments_normalized.jsonl").exists()
    assert (output_dir / "comments_normalized.csv").exists()
    assert (output_dir / "comments_for_llm.txt").exists()
    assert (output_dir / "comments.xlsx").exists()
    assert (output_dir / "manifest.json").exists()
    assert (output_dir / "completeness_report.json").exists()
