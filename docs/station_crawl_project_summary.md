# 高铁站四平台评论采集项目总结

## 项目定位

本项目基于 MediaCrawler 改造，面向“高铁站舆情与评论数据采集”场景。当前验证任务以“重庆东站”为例，目标是在小红书、抖音、快手、微博四个平台检索站名相关内容，采集帖子信息、一级评论和二级评论，并输出适合后续上传给大模型做情绪分析的数据文件。

本阶段只处理采集、记录、存储、快照、完整性校验和导出，不在爬取阶段做情绪分类。

## 已完成的工程化能力

### 统一站点采集入口

新增 `tools.station_crawl` 任务入口，支持按站名创建一次独立采集任务：

```powershell
.\.venv\Scripts\python.exe -m tools.station_crawl run --station "重庆东站" --run-id chongqing_east_station --parallel 4
```

默认平台为：

- `xhs`：小红书
- `dy`：抖音
- `ks`：快手
- `wb`：微博

四个平台会在同一次任务中独立启动，原始数据独立写入 `data/runs/<run_id>/raw/` 下的平台目录。

### 状态监控

任务状态记录在：

```text
data/runs/<run_id>/state.json
```

可通过命令查看每个平台是否仍在写入评论：

```powershell
.\.venv\Scripts\python.exe -m tools.station_crawl status --run-id chongqing_east_station --watch-seconds 10
```

状态记录包含：

- 平台运行状态：`pending`、`running`、`complete`、`partial`、`blocked`、`failed`、`interrupted`
- 最近错误码：登录失败、验证码、安全验证、接口空结果、超时等
- 进程返回码
- 最近评论写入时间
- 评论文件行数变化
- 平台日志路径

### 快照能力

采集过程中可以不中断爬虫，复制一份当前数据快照：

```powershell
.\.venv\Scripts\python.exe -m tools.station_crawl snapshot --run-id chongqing_east_station
```

快照输出到：

```text
data/runs/<run_id>/snapshots/<snapshot_name>/
```

快照会生成 `snapshot_manifest.json`，记录复制的文件、源文件大小、快照大小、JSONL 行数和被丢弃的无效行数。对 JSONL 文件会逐行校验，避免把爬虫正在写入的半截 JSON 行带入导出结果。

### 统一导出

采集结束后，或在任意快照基础上，可以导出大模型分析所需文件：

```powershell
.\.venv\Scripts\python.exe -m tools.station_crawl export --run-id chongqing_east_station
```

导出目录：

```text
data/runs/<run_id>/exports/<timestamp>/
```

主要输出：

- `comments_normalized.jsonl`：结构化评论数据
- `comments_normalized.csv`：表格检查版
- `comments.xlsx`：Excel 汇总文件
- `comments_for_llm.txt`：适合直接上传给大模型的文本
- `manifest.json`：导出统计和来源文件
- `completeness_report.json`：帖子评论抓取完整性报告

### 数据完整性处理

导出阶段会统一不同平台的字段，并按以下键去重：

```text
platform + content_id + comment_id
```

同时会识别一级评论和二级评论关系，保留：

- `comment_id`
- `parent_comment_id`
- `comment_level`
- `thread_key`
- 帖子标题、正文、URL、作者信息
- 评论内容、作者、IP 属地、点赞数

### 运行稳定性优化

当前分支已完成以下稳定性改造：

- 状态文件写入加锁，避免多个平台同时更新 `state.json` 时互相覆盖
- JSON 状态文件使用临时文件原子替换，降低写坏文件风险
- 命令日志和状态文件中的 cookie 自动脱敏
- 每次 run 使用独立 checkpoint 目录，避免不同任务共享断点
- 子进程中断时会标记 `interrupted` 并尝试终止对应平台进程
- 子进程环境强制 `PYTHONUTF8=1` 和 `PYTHONIOENCODING=utf-8`，缓解 Windows 编码问题
- CDP 模式下四个平台分配不同调试端口，避免都抢占 `9222`

## 当前已知问题

### 平台登录与风控

小红书、微博等平台可能识别自动化行为，出现登录失败、验证码、安全验证或账号风控。本项目只记录这些状态，不实现验证码绕过、封控规避、批量账号规避等高风险能力。

### 平台接口空结果

抖音曾出现搜索返回空结果的情况。当前会将这类情况标记为 `partial` 或记录为平台错误，避免误判为全量成功。

### 检索覆盖仍依赖平台搜索结果

当前策略只按用户输入站名检索，例如“重庆东站”。不做自动关键词扩展，不主动增加“空旷”“浪费资源”等情绪词，因为这会改变数据采集口径，影响后续论证的客观性。

### 完整评论无法保证绝对全量

社交平台搜索排序、登录状态、反爬限制、接口分页和账号权限都会影响可见内容。本项目能记录“已抓取数量”和“帖子声明评论数”的差异，但不能保证平台不可见数据被采集。

## 推荐工作流

1. 启动四平台任务：

```powershell
.\.venv\Scripts\python.exe -m tools.station_crawl run --station "重庆东站" --run-id chongqing_east_station --parallel 4
```

2. 查看状态：

```powershell
.\.venv\Scripts\python.exe -m tools.station_crawl status --run-id chongqing_east_station --watch-seconds 10
```

3. 不中断采集生成快照：

```powershell
.\.venv\Scripts\python.exe -m tools.station_crawl snapshot --run-id chongqing_east_station
```

4. 导出大模型分析文件：

```powershell
.\.venv\Scripts\python.exe -m tools.station_crawl export --run-id chongqing_east_station
```

## 后续优化建议

- 增加单平台补抓命令：帖子已抓到后，只补一级评论和二级评论
- 在 `completeness_report.json` 中增加按平台、按帖子排序的缺口视图
- 增加失败平台重试策略，但保持低并发和人工确认
- 支持将导出结果自动压缩成一个上传包
- 增加采集任务日志摘要，方便复盘每个平台的阻塞原因

## 私有独立项目建议

建议新建一个独立 private repository，用于保存当前站点评论采集版本，避免和上游 MediaCrawler fork 混在一起。

建议仓库名：

```text
station-comment-crawler
```

建议描述：

```text
Station-focused multi-platform comment crawler with snapshot, completeness report, Excel and LLM export.
```

建议默认分支：

```text
main
```

推荐创建空 private repo 后，从当前本地仓库推送：

```powershell
git remote add private https://github.com/EzYan147/station-comment-crawler.git
git push -u private codex/station-crawl-optimization:main
```
