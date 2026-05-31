import json
from pathlib import Path
from argparse import Namespace

from tools.export_llm_dataset import export_dataset, normalize_dataset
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
