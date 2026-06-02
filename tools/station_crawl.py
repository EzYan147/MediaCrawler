# -*- coding: utf-8 -*-
"""Station-oriented crawl task orchestration.

This module keeps the crawler's per-platform behavior intact and adds a thin
task layer for station projects: run, status, snapshot, and export.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import sys
import threading
import time
from collections import Counter, defaultdict, deque
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from tools.export_llm_dataset import (
    PLATFORM_SPECS,
    _first_value,
    _is_root_parent,
    _normalize_id,
    export_dataset,
    load_platform_records,
    normalize_dataset,
    parse_platforms,
)


SUPPORTED_PLATFORMS = ("xhs", "dy", "ks", "wb")
PLATFORM_STORE_DIRS = {
    "xhs": "xhs",
    "dy": "douyin",
    "ks": "kuaishou",
    "wb": "weibo",
}
PLATFORM_NAMES = {
    "xhs": "小红书",
    "dy": "抖音",
    "ks": "快手",
    "wb": "微博",
}
PLATFORM_CDP_PORT_OFFSETS = {
    "xhs": 0,
    "dy": 1,
    "ks": 2,
    "wb": 3,
}
RUNS_DIR = Path("data") / "runs"
CRAWLER_TYPE = "search"
SENSITIVE_COMMAND_FLAGS = {"--cookies"}
STATE_FILE_LOCK = threading.Lock()
ACTIVE_PROCESSES: Dict[str, Any] = {}


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def slugify(value: str) -> str:
    value = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", value.strip())
    return value.strip("_") or "station"


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f"{path.name}.tmp")
    temp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp_path.replace(path)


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


def run_dir(run_id: str) -> Path:
    return RUNS_DIR / run_id


def state_path(task_dir: Path) -> Path:
    return task_dir / "state.json"


def config_path(task_dir: Path) -> Path:
    return task_dir / "run_config.json"


def raw_dir(task_dir: Path) -> Path:
    return task_dir / "raw"


def snapshots_dir(task_dir: Path) -> Path:
    return task_dir / "snapshots"


def exports_dir(task_dir: Path) -> Path:
    return task_dir / "exports"


def init_state(task_dir: Path, args: argparse.Namespace, run_id: str) -> Dict[str, Any]:
    platforms = args.platforms
    state = {
        "run_id": run_id,
        "station": args.station,
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "raw_dir": str(raw_dir(task_dir)),
        "platforms": {
            platform: {
                "name": PLATFORM_NAMES[platform],
                "status": "pending",
                "return_code": None,
                "started_at": "",
                "finished_at": "",
                "error_code": "",
                "last_error": "",
                "log_path": str(task_dir / "logs" / f"{platform}.log"),
                "command": [],
            }
            for platform in platforms
        },
    }
    write_json(state_path(task_dir), state)
    write_json(
        config_path(task_dir),
        {
            "run_id": run_id,
            "station": args.station,
            "platforms": platforms,
            "login_type": args.login_type,
            "weibo_login_type": args.weibo_login_type,
            "max_notes_count": args.max_notes_count,
            "max_comments_count": args.max_comments_count,
            "parallel": effective_parallel(platforms, args.parallel),
            "requested_parallel": args.parallel,
            "platform_inner_concurrency": args.platform_inner_concurrency,
            "checkpoint_dir": str(task_dir / "checkpoints"),
            "cdp_debug_port_base": args.cdp_debug_port,
            "cdp_debug_ports": {
                platform: platform_cdp_debug_port(args.cdp_debug_port, platform)
                for platform in platforms
            },
            "created_at": state["created_at"],
        },
    )
    return state


def update_platform_state(task_dir: Path, platform: str, **updates: Any) -> None:
    safe_updates = dict(updates)
    if "command" in safe_updates:
        safe_updates["command"] = sanitize_command(safe_updates["command"])
    path = state_path(task_dir)
    with STATE_FILE_LOCK:
        state = read_json(path, {})
        state.setdefault("platforms", {}).setdefault(platform, {})
        state["platforms"][platform].update(safe_updates)
        state["updated_at"] = now_iso()
        write_json(path, state)


def bool_text(value: bool) -> str:
    return "true" if value else "false"


def effective_parallel(platforms: Sequence[str], requested_parallel: int) -> int:
    return max(1, min(requested_parallel, len(platforms)))


def platform_cdp_debug_port(base_port: int, platform: str) -> int:
    return base_port + PLATFORM_CDP_PORT_OFFSETS.get(platform, 0)


def platform_login_type(args: argparse.Namespace, platform: str) -> str:
    if platform == "wb" and args.weibo_login_type:
        return args.weibo_login_type
    return args.login_type


def build_crawl_command(args: argparse.Namespace, platform: str, task_dir: Path) -> List[str]:
    cdp_debug_port = platform_cdp_debug_port(args.cdp_debug_port, platform)
    command = [
        sys.executable,
        "main.py",
        "--platform",
        platform,
        "--lt",
        platform_login_type(args, platform),
        "--type",
        CRAWLER_TYPE,
        "--keywords",
        args.station,
        "--get_comment",
        bool_text(args.get_comment),
        "--get_sub_comment",
        bool_text(args.get_sub_comment),
        "--save_data_option",
        "jsonl",
        "--save_data_path",
        str(raw_dir(task_dir)),
        "--max_notes_count",
        str(args.max_notes_count),
        "--max_comments_count_singlenotes",
        str(args.max_comments_count),
        "--max_concurrency_num",
        str(args.platform_inner_concurrency),
        "--headless",
        bool_text(args.headless),
        "--enable_cdp_mode",
        bool_text(args.enable_cdp_mode),
        "--cdp_debug_port",
        str(cdp_debug_port),
    ]
    if args.cookies:
        command.extend(["--cookies", args.cookies])
    return command


def build_child_env(task_dir: Path) -> Dict[str, str]:
    checkpoint_path = task_dir / "checkpoints"
    checkpoint_path.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["MEDIA_CRAWLER_CHECKPOINT_DIR"] = str(checkpoint_path)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def classify_exit_legacy(return_code: int, output_tail: Iterable[str]) -> tuple[str, str]:
    if return_code == 0:
        return "complete", ""

    tail_text = "\n".join(output_tail)
    blocked_markers = [
        "login failed",
        "qrcode",
        "captcha",
        "cookie may be invalid",
        "验证码",
        "风控",
        "请完成安全验证",
        "Timeout",
    ]
    if any(marker.lower() in tail_text.lower() for marker in blocked_markers):
        return "blocked", tail_text[-1000:]
    return "failed", tail_text[-1000:]


def classify_exit(return_code: int, output_tail: Iterable[str]) -> tuple[str, str, str]:
    if return_code == 0:
        return "complete", "", ""

    tail_text = "\n".join(output_tail)
    tail_lower = tail_text.lower()
    error_message = tail_text[-1000:]

    if "login" in tail_lower and ("timeout" in tail_lower or "qrcode" in tail_lower):
        return "blocked", "login_failed", error_message

    marker_groups = [
        (
            "captcha_required",
            [
                "captcha",
                "\u9a8c\u8bc1\u7801",
                "\u8bf7\u5b8c\u6210\u5b89\u5168\u9a8c\u8bc1",
                "\u5b89\u5168\u9a8c\u8bc1",
            ],
            "blocked",
        ),
        (
            "risk_controlled",
            ["\u98ce\u63a7", "risk control", "risk-control", "account risk"],
            "blocked",
        ),
        (
            "login_failed",
            [
                "login failed",
                "cookie may be invalid",
                "login state result: false",
                "not logged",
                "invalid cookie",
            ],
            "blocked",
        ),
        (
            "interface_empty",
            ["aweme_list:[]", "is empty,none", "is empty, none", "empty result"],
            "partial",
        ),
        ("timeout", ["timeouterror", "timeout"], "failed"),
    ]
    for error_code, markers, status in marker_groups:
        if any(marker.lower() in tail_lower for marker in markers):
            return status, error_code, error_message
    return "failed", "crawler_error", error_message


async def pipe_platform_output(
    platform: str,
    stream: asyncio.StreamReader,
    log_path: Path,
    output_tail: deque[str],
) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8", errors="replace") as log_file:
        while True:
            line = await stream.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").rstrip()
            if not text:
                continue
            output_tail.append(text)
            log_file.write(text + "\n")
            log_file.flush()
            print(f"[{platform}] {text}")


async def terminate_process(process: Any, timeout_seconds: int = 10) -> None:
    if process.returncode is not None:
        return
    process.terminate()
    try:
        await asyncio.wait_for(process.wait(), timeout=timeout_seconds)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()


def mark_unfinished_interrupted(task_dir: Path, platforms: Sequence[str]) -> None:
    state = read_json(state_path(task_dir), {})
    for platform in platforms:
        platform_state = state.get("platforms", {}).get(platform, {})
        if platform_state.get("status") in {"pending", "running"}:
            update_platform_state(
                task_dir,
                platform,
                status="interrupted",
                finished_at=now_iso(),
                error_code="interrupted",
                last_error="Task was interrupted before this platform completed.",
            )


async def run_platform(args: argparse.Namespace, platform: str, task_dir: Path, semaphore: asyncio.Semaphore) -> int:
    async with semaphore:
        command = build_crawl_command(args, platform, task_dir)
        log_path = task_dir / "logs" / f"{platform}.log"
        update_platform_state(
            task_dir,
            platform,
            status="running",
            started_at=now_iso(),
            command=command,
            log_path=str(log_path),
            error_code="",
            last_error="",
        )

        output_tail: deque[str] = deque(maxlen=200)
        try:
            process = await asyncio.create_subprocess_exec(
                *command,
                cwd=str(Path.cwd()),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=build_child_env(task_dir),
            )
        except Exception as exc:
            update_platform_state(
                task_dir,
                platform,
                status="failed",
                return_code=None,
                finished_at=now_iso(),
                error_code="process_start_failed",
                last_error=repr(exc),
            )
            print(f"[{platform}] failed to start: {exc!r}")
            return 1

        ACTIVE_PROCESSES[platform] = process
        try:
            assert process.stdout is not None
            await pipe_platform_output(platform, process.stdout, log_path, output_tail)
            return_code = await process.wait()
        except asyncio.CancelledError:
            await terminate_process(process)
            update_platform_state(
                task_dir,
                platform,
                status="interrupted",
                return_code=process.returncode,
                finished_at=now_iso(),
                error_code="interrupted",
                last_error="Task was interrupted and the child process was terminated.",
            )
            raise
        finally:
            ACTIVE_PROCESSES.pop(platform, None)

        status, error_code, error = classify_exit(return_code, output_tail)
        update_platform_state(
            task_dir,
            platform,
            status=status,
            return_code=return_code,
            finished_at=now_iso(),
            error_code=error_code,
            last_error=error,
        )
        print(f"[{platform}] exited with code {return_code}, status={status}, error_code={error_code or '-'}")
        return return_code


async def run_task(args: argparse.Namespace) -> int:
    run_id = args.run_id or f"{slugify(args.station)}_{now_stamp()}"
    task_dir = run_dir(run_id)
    task_dir.mkdir(parents=True, exist_ok=True)
    raw_dir(task_dir).mkdir(parents=True, exist_ok=True)

    if not state_path(task_dir).exists():
        init_state(task_dir, args, run_id)

    semaphore = asyncio.Semaphore(effective_parallel(args.platforms, args.parallel))
    tasks = [
        asyncio.create_task(run_platform(args, platform, task_dir, semaphore), name=f"station-crawl-{platform}")
        for platform in args.platforms
    ]
    try:
        results = await asyncio.gather(*tasks)
    except asyncio.CancelledError:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        mark_unfinished_interrupted(task_dir, args.platforms)
        raise
    if args.export:
        snapshot_path = create_snapshot(task_dir, args.snapshot_name)
        export_from_input(task_dir, snapshot_path, args.station, args.platforms, args.date)
    return 0 if all(code == 0 for code in results) else 1


def count_lines(path: Path) -> int:
    if not path.exists():
        return 0
    with path.open("r", encoding="utf-8", errors="replace") as f:
        return sum(1 for _ in f)


def latest_file_stats(base_dir: Path, platform: str, item_type: str) -> Dict[str, Any]:
    store_dir = PLATFORM_STORE_DIRS[platform]
    files = []
    for ext in ("jsonl", "json", "csv"):
        files.extend((base_dir / store_dir / ext).glob(f"*_{item_type}_*.{ext}"))
        files.extend((base_dir / platform / ext).glob(f"*_{item_type}_*.{ext}"))
    files = sorted(set(files), key=lambda item: item.stat().st_mtime, reverse=True)
    if not files:
        return {"path": "", "length": 0, "lines": 0, "last_write_time": ""}
    path = files[0]
    stat = path.stat()
    return {
        "path": str(path),
        "length": stat.st_size,
        "lines": count_lines(path) if path.suffix in {".jsonl", ".csv"} else 0,
        "last_write_time": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
    }


def inspect_data_activity(base_dir: Path, platforms: Sequence[str], watch_seconds: int = 0) -> Dict[str, Any]:
    before = {
        platform: {
            "contents": latest_file_stats(base_dir, platform, "contents"),
            "comments": latest_file_stats(base_dir, platform, "comments"),
        }
        for platform in platforms
    }
    if watch_seconds > 0:
        time.sleep(watch_seconds)
    after = {
        platform: {
            "contents": latest_file_stats(base_dir, platform, "contents"),
            "comments": latest_file_stats(base_dir, platform, "comments"),
        }
        for platform in platforms
    }
    for platform in platforms:
        before_comments = before[platform]["comments"]
        after_comments = after[platform]["comments"]
        after[platform]["comments_active"] = (
            before_comments.get("length") != after_comments.get("length")
            or before_comments.get("lines") != after_comments.get("lines")
            or before_comments.get("last_write_time") != after_comments.get("last_write_time")
        )
        after[platform]["comments_delta_lines"] = after_comments.get("lines", 0) - before_comments.get("lines", 0)
        after[platform]["comments_delta_bytes"] = after_comments.get("length", 0) - before_comments.get("length", 0)
    return after


def runtime_seconds(started_at: str, finished_at: str = "") -> Optional[int]:
    if not started_at:
        return None
    try:
        start = datetime.fromisoformat(started_at)
        end = datetime.fromisoformat(finished_at) if finished_at else datetime.now()
    except ValueError:
        return None
    return max(0, int((end - start).total_seconds()))


def status_command(args: argparse.Namespace) -> int:
    task_dir = run_dir(args.run_id)
    state = read_json(state_path(task_dir), {})
    config = read_json(config_path(task_dir), {})
    platforms = args.platforms or config.get("platforms") or list(SUPPORTED_PLATFORMS)
    activity = inspect_data_activity(raw_dir(task_dir), platforms, watch_seconds=args.watch_seconds)

    result = {
        "run_id": args.run_id,
        "station": state.get("station") or config.get("station", ""),
        "state": state,
        "activity": activity,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    print(f"Run: {args.run_id}")
    print(f"Station: {result['station']}")
    for platform in platforms:
        platform_state = state.get("platforms", {}).get(platform, {})
        comments = activity[platform]["comments"]
        active = "yes" if activity[platform]["comments_active"] else "no"
        runtime = runtime_seconds(platform_state.get("started_at", ""), platform_state.get("finished_at", ""))
        runtime_text = f"{runtime}s" if runtime is not None else ""
        print(
            f"{platform}({PLATFORM_NAMES[platform]}): "
            f"status={platform_state.get('status', 'unknown')}, "
            f"error_code={platform_state.get('error_code', '') or '-'}, "
            f"return_code={platform_state.get('return_code', '')}, "
            f"comment_lines={comments.get('lines', 0)}, "
            f"delta_lines={activity[platform]['comments_delta_lines']}, "
            f"active={active}, "
            f"runtime={runtime_text}, "
            f"last_write={comments.get('last_write_time', '')}"
        )
        if platform_state.get("log_path"):
            print(f"  log: {platform_state['log_path']}")
        if platform_state.get("last_error"):
            print(f"  last_error: {platform_state['last_error'][:300]}")
    return 0


def copy_jsonl_for_snapshot(source: Path, target: Path) -> Dict[str, Any]:
    stats = {
        "relative_path": "",
        "source_bytes": source.stat().st_size,
        "copied_bytes": 0,
        "source_lines": 0,
        "copied_lines": 0,
        "dropped_invalid_lines": 0,
        "copied_as": "validated_jsonl",
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open("r", encoding="utf-8", errors="replace") as src, target.open("w", encoding="utf-8") as dst:
        for line in src:
            stats["source_lines"] += 1
            clean_line = line.rstrip("\r\n")
            if not clean_line.strip():
                continue
            try:
                json.loads(clean_line)
            except json.JSONDecodeError:
                stats["dropped_invalid_lines"] += 1
                continue
            dst.write(clean_line + "\n")
            stats["copied_lines"] += 1
    stats["copied_bytes"] = target.stat().st_size if target.exists() else 0
    return stats


def copy_file_for_snapshot(source: Path, target: Path) -> Dict[str, Any]:
    if source.suffix == ".jsonl":
        return copy_jsonl_for_snapshot(source, target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    return {
        "relative_path": "",
        "source_bytes": source.stat().st_size,
        "copied_bytes": target.stat().st_size,
        "source_lines": None,
        "copied_lines": None,
        "dropped_invalid_lines": 0,
        "copied_as": "raw_file",
    }


def copy_tree_for_snapshot(source: Path, target: Path) -> Dict[str, Any]:
    manifest = {
        "source_raw_dir": str(source),
        "snapshot_raw_dir": str(target),
        "files": [],
        "skipped_files": [],
    }
    if not source.exists():
        return manifest

    for path in sorted(source.rglob("*")):
        relative_path = path.relative_to(source)
        destination = target / relative_path
        if path.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
            continue
        try:
            file_stats = copy_file_for_snapshot(path, destination)
        except FileNotFoundError:
            manifest["skipped_files"].append(str(relative_path).replace("\\", "/"))
            continue
        file_stats["relative_path"] = str(relative_path).replace("\\", "/")
        manifest["files"].append(file_stats)
    return manifest


def create_snapshot(task_dir: Path, snapshot_name: str = "") -> Path:
    snapshot_name = snapshot_name or now_stamp()
    target = snapshots_dir(task_dir) / snapshot_name
    target.mkdir(parents=True, exist_ok=True)
    source = raw_dir(task_dir)
    snapshot_manifest = {
        "created_at": now_iso(),
        "task_dir": str(task_dir),
        "snapshot_dir": str(target),
        "metadata_files": [],
    }
    snapshot_manifest.update(copy_tree_for_snapshot(source, target / "raw"))
    for metadata in (state_path(task_dir), config_path(task_dir)):
        if metadata.exists():
            shutil.copy2(metadata, target / metadata.name)
            snapshot_manifest["metadata_files"].append(metadata.name)
    write_json(target / "snapshot_manifest.json", snapshot_manifest)
    return target


def snapshot_command(args: argparse.Namespace) -> int:
    task_dir = run_dir(args.run_id)
    snapshot_path = create_snapshot(task_dir, args.snapshot_name)
    print(f"Snapshot: {snapshot_path}")
    return 0


def parse_int(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(float(str(value).replace(",", "")))
    except ValueError:
        return None


def build_completeness_report(
    input_dir: Path,
    platforms: Sequence[str],
    station: str,
    date: Optional[str] = None,
) -> Dict[str, Any]:
    posts: List[Dict[str, Any]] = []
    platform_summary: Dict[str, Any] = {}

    for platform in platforms:
        spec = PLATFORM_SPECS[platform]
        contents, comments, source_files = load_platform_records(input_dir, platform, CRAWLER_TYPE, date)
        comments_by_content: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for comment in comments:
            content_id = _normalize_id(_first_value(comment, spec.comment_content_id_fields))
            if content_id:
                comments_by_content[content_id].append(comment)

        status_counter = Counter()
        for content in contents:
            content_id = _normalize_id(_first_value(content, spec.content_id_fields))
            if not content_id:
                continue
            content_comments = comments_by_content.get(content_id, [])
            root_comments = [
                comment
                for comment in content_comments
                if _is_root_parent(_normalize_id(comment.get("parent_comment_id")), _normalize_id(comment.get("comment_id")))
            ]
            sub_comments = [comment for comment in content_comments if comment not in root_comments]
            declared = parse_int(_first_value(content, spec.content_comment_count_fields, ""))
            saved_total = len(content_comments)
            if declared is None:
                status = "unknown"
                gap: Any = ""
            else:
                gap = max(declared - saved_total, 0)
                if gap == 0:
                    status = "complete"
                elif saved_total > 0:
                    status = "partial"
                else:
                    status = "pending"
            status_counter[status] += 1
            posts.append(
                {
                    "platform": platform,
                    "platform_name": PLATFORM_NAMES[platform],
                    "content_id": content_id,
                    "content_title": _first_value(content, spec.content_title_fields, ""),
                    "content_url": _first_value(content, spec.content_url_fields, ""),
                    "declared_comment_count": declared,
                    "saved_total_comments": saved_total,
                    "saved_level_1_comments": len(root_comments),
                    "saved_level_2_comments": len(sub_comments),
                    "comment_gap": gap,
                    "status": status,
                }
            )

        platform_summary[platform] = {
            "platform_name": PLATFORM_NAMES[platform],
            "content_records": len(contents),
            "comment_records": len(comments),
            "source_files": source_files,
            "status_counts": dict(status_counter),
        }

    return {
        "created_at": now_iso(),
        "station": station,
        "input_dir": str(input_dir),
        "platforms": platform_summary,
        "posts": sorted(posts, key=lambda item: (item["platform"], str(item["content_id"]))),
    }


def latest_snapshot_raw(task_dir: Path) -> Optional[Path]:
    candidates = [path / "raw" for path in snapshots_dir(task_dir).iterdir() if (path / "raw").exists()] if snapshots_dir(task_dir).exists() else []
    if not candidates:
        return None
    return sorted(candidates, key=lambda path: path.stat().st_mtime, reverse=True)[0]


def export_from_input(
    task_dir: Path,
    input_root: Path,
    station: str,
    platforms: Sequence[str],
    date: Optional[str],
) -> Dict[str, str]:
    input_dir = input_root / "raw" if (input_root / "raw").exists() else input_root
    export_dir = exports_dir(task_dir) / now_stamp()
    dataset_name = task_dir.name
    completeness = build_completeness_report(input_dir, platforms, station, date=date)
    completeness_path = export_dir / "completeness_report.json"
    write_json(completeness_path, completeness)

    records, manifest = normalize_dataset(
        input_dir=input_dir,
        platforms=platforms,
        crawler_type=CRAWLER_TYPE,
        date=date,
        keyword=station,
    )
    outputs = export_dataset(
        records=records,
        manifest=manifest,
        output_dir=export_dir,
        dataset_name=dataset_name,
        max_chars=120_000,
        records_per_chunk=200,
        write_excel=True,
        write_single_txt=True,
        completeness_report=completeness,
    )

    standard_outputs = {
        "comments_normalized.jsonl": outputs["jsonl"],
        "comments_normalized.csv": outputs["csv"],
        "comments_for_llm.txt": outputs["single_txt"],
        "comments.xlsx": outputs["xlsx"],
        "manifest.json": outputs["manifest"],
    }
    for standard_name, source_path in standard_outputs.items():
        shutil.copy2(source_path, export_dir / standard_name)
    outputs["output_dir"] = str(export_dir)
    outputs["completeness_report"] = str(export_dir / "completeness_report.json")
    return outputs


def export_command(args: argparse.Namespace) -> int:
    task_dir = run_dir(args.run_id)
    config = read_json(config_path(task_dir), {})
    station = args.station or config.get("station", "")
    platforms = args.platforms or config.get("platforms") or list(SUPPORTED_PLATFORMS)

    if args.input_dir:
        input_root = Path(args.input_dir)
    elif args.from_raw:
        input_root = raw_dir(task_dir)
    elif args.snapshot_name:
        input_root = snapshots_dir(task_dir) / args.snapshot_name
    else:
        input_root = create_snapshot(task_dir, "")

    outputs = export_from_input(task_dir, input_root, station, platforms, args.date)
    print(f"Export directory: {outputs['output_dir']}")
    print(f"JSONL: {outputs['jsonl']}")
    print(f"CSV: {outputs['csv']}")
    print(f"TXT: {outputs['single_txt']}")
    print(f"Excel: {outputs['xlsx']}")
    print(f"Completeness: {outputs['completeness_report']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Station crawl task manager.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="Run station crawl across platforms.")
    run_parser.add_argument("--station", required=True, help="Station name, e.g. 重庆东站.")
    run_parser.add_argument("--run-id", default="", help="Optional run id. Defaults to station_timestamp.")
    run_parser.add_argument("--platforms", type=parse_platforms, default=list(SUPPORTED_PLATFORMS))
    run_parser.add_argument("--login-type", default="qrcode", choices=["qrcode", "phone", "cookie"])
    run_parser.add_argument("--weibo-login-type", default="phone", choices=["qrcode", "phone", "cookie"])
    run_parser.add_argument("--cookies", default="")
    run_parser.add_argument("--max-notes-count", type=int, default=9999)
    run_parser.add_argument("--max-comments-count", type=int, default=100000)
    run_parser.add_argument("--platform-inner-concurrency", type=int, default=1)
    run_parser.add_argument("--parallel", type=int, default=4)
    run_parser.add_argument("--get-comment", action=argparse.BooleanOptionalAction, default=True)
    run_parser.add_argument("--get-sub-comment", action=argparse.BooleanOptionalAction, default=True)
    run_parser.add_argument("--headless", action=argparse.BooleanOptionalAction, default=False)
    run_parser.add_argument("--enable-cdp-mode", action=argparse.BooleanOptionalAction, default=True)
    run_parser.add_argument("--cdp-debug-port", type=int, default=9222, help="Base CDP port. Each platform gets a deterministic offset.")
    run_parser.add_argument("--export", action="store_true", help="Snapshot and export after crawlers exit.")
    run_parser.add_argument("--snapshot-name", default="")
    run_parser.add_argument("--date", default=None)

    status_parser = subparsers.add_parser("status", help="Show run status and file activity.")
    status_parser.add_argument("--run-id", required=True)
    status_parser.add_argument("--platforms", type=parse_platforms, default=None)
    status_parser.add_argument("--watch-seconds", type=int, default=0)
    status_parser.add_argument("--json", action="store_true")

    snapshot_parser = subparsers.add_parser("snapshot", help="Copy current raw data without stopping crawlers.")
    snapshot_parser.add_argument("--run-id", required=True)
    snapshot_parser.add_argument("--snapshot-name", default="")

    export_parser = subparsers.add_parser("export", help="Export JSONL/CSV/TXT/Excel from a snapshot or raw data.")
    export_parser.add_argument("--run-id", required=True)
    export_parser.add_argument("--station", default="")
    export_parser.add_argument("--platforms", type=parse_platforms, default=None)
    export_parser.add_argument("--snapshot-name", default="")
    export_parser.add_argument("--input-dir", default="")
    export_parser.add_argument("--from-raw", action="store_true")
    export_parser.add_argument("--date", default=None)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "run":
        try:
            return asyncio.run(run_task(args))
        except KeyboardInterrupt:
            print("Interrupted.")
            return 130
    if args.command == "status":
        return status_command(args)
    if args.command == "snapshot":
        return snapshot_command(args)
    if args.command == "export":
        return export_command(args)
    raise ValueError(f"Unsupported command: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
