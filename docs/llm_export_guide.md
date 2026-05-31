# 大模型分析数据导出指南

本阶段只做数据采集、记录和整理，不做情绪判断。建议采集时保存为 JSONL，然后用统一导出工具生成可上传给大模型的文件。

## 推荐采集命令

推荐使用站点任务入口。它会为一次采集创建独立 `run_id`，四个平台原始数据独立存储，并支持状态查看、不中断快照和统一导出。

```powershell
uv run python -m tools.station_crawl run --station "重庆东站" --platforms xhs,dy,ks,wb --parallel 4
```

`--parallel 4` 会同时启动四个平台；CDP 模式下会为四个平台分配独立调试端口，避免都抢占 `9222`。

查看任务状态，观察某个平台是否还在写评论：

```powershell
uv run python -m tools.station_crawl status --run-id 重庆东站_20260529_131631 --watch-seconds 60
```

不中断抓取，复制当前快照：

```powershell
uv run python -m tools.station_crawl snapshot --run-id 重庆东站_20260529_131631
```

从当前数据生成 JSONL、CSV、Excel、LLM TXT 和完整性报告：

```powershell
uv run python -m tools.station_crawl export --run-id 重庆东站_20260529_131631
```

默认只使用输入站名作为检索词，不做“空旷、人少、浪费”等关键词扩展；遇到登录、验证码、风控等异常时记录状态，不做验证码绕过或封控规避。

最省事的方式是一条命令同时启动四个平台，采集结束后自动导出统一文件：

```powershell
uv run python -m tools.run_multi_platform_crawl --keywords "重庆东站" --platforms xhs,dy,ks,wb --save_data_option jsonl --max-notes-count 9999 --max-comments-count 100000 --platform-inner-concurrency 1 --parallel 4 --export --dataset-name chongqing_east_station
```

如果机器压力较大，或首次扫码登录时窗口太多，可以把 `--parallel 4` 改成 `--parallel 1` 或 `--parallel 2`。

微博如果遇到账号密码登录或图形验证码，建议单独使用本机 Chrome/Edge 的 CDP 模式：

```powershell
uv run python main.py --platform wb --lt phone --type search --keywords "重庆东站" --get_comment true --get_sub_comment true --save_data_option jsonl --max_notes_count 9999 --max_comments_count_singlenotes 100000 --max_concurrency_num 1 --enable_cdp_mode true
```

如果想单独观察每个平台，也可以分别在四个终端运行。首次运行需要完成对应平台登录。

```powershell
uv run python main.py --platform xhs --lt qrcode --type search --keywords "重庆东站" --get_comment true --get_sub_comment true --save_data_option jsonl --max_notes_count 9999 --max_comments_count_singlenotes 100000 --max_concurrency_num 1
uv run python main.py --platform dy --lt qrcode --type search --keywords "重庆东站" --get_comment true --get_sub_comment true --save_data_option jsonl --max_notes_count 9999 --max_comments_count_singlenotes 100000 --max_concurrency_num 1
uv run python main.py --platform ks --lt qrcode --type search --keywords "重庆东站" --get_comment true --get_sub_comment true --save_data_option jsonl --max_notes_count 9999 --max_comments_count_singlenotes 100000 --max_concurrency_num 1
uv run python main.py --platform wb --lt qrcode --type search --keywords "重庆东站" --get_comment true --get_sub_comment true --save_data_option jsonl --max_notes_count 9999 --max_comments_count_singlenotes 100000 --max_concurrency_num 1
```

输出位置默认是：

- `data/xhs/jsonl/search_contents_日期.jsonl`
- `data/xhs/jsonl/search_comments_日期.jsonl`
- 其他平台同理

## 统一导出

采集完成后运行：

```powershell
uv run python -m tools.export_llm_dataset --keyword "重庆东站" --platforms xhs,dy,ks,wb --crawler-type search --dataset-name chongqing_east_station
```

导出位置默认是 `data/llm_exports/`，包含：

- `chongqing_east_station_comments.jsonl`：结构化全量评论，适合程序化处理。
- `chongqing_east_station_comments.csv`：表格版，适合检查和筛选。
- `chongqing_east_station_upload_part_001.txt` 等：分片文本，适合直接上传给大模型。
- `chongqing_east_station_manifest.json`：导出统计和来源文件清单。

## 字段说明

每条评论会统一包含：

- `platform` / `platform_name`
- `source_keyword`
- `content_id` / `content_url`
- `content_title` / `content_text`
- `comment_id` / `parent_comment_id` / `comment_level`
- `comment_content`
- `comment_author_name` / `comment_ip_location`
- `comment_like_count` / `sub_comment_count`
- `llm_text`

`comment_level = 1` 表示一级评论，`comment_level = 2` 表示二级评论。后续做情绪分析时，优先上传 `*_upload_part_*.txt`；如果模型或平台支持 JSONL，也可以上传 `*_comments.jsonl`。
