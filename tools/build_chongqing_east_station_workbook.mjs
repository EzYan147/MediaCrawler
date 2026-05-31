import fs from "node:fs/promises";
import path from "node:path";
import { SpreadsheetFile, Workbook } from "@oai/artifact-tool";

const exportDir = "C:/Users/GYY-07/MediaCrawler/data/llm_exports/snapshot_20260529_131631";
const analysisPath = path.join(exportDir, "chongqing_east_station_snapshot_20260529_131631_analysis.json");
const classifiedCsvPath = path.join(exportDir, "chongqing_east_station_snapshot_20260529_131631_sentiment_classified.csv");
const outputPath = path.join(exportDir, "chongqing_east_station_sentiment_summary_20260529_131631.xlsx");

const palette = {
  navy: "#17324D",
  blue: "#2F75B5",
  teal: "#0F766E",
  green: "#2E7D32",
  red: "#C0392B",
  amber: "#D98C00",
  gray: "#F3F6F8",
  lightBlue: "#EAF3FA",
  lightGreen: "#EAF6EF",
  lightRed: "#FBEAEA",
  lightAmber: "#FFF4DE",
  border: "#D9E2EA",
  text: "#1F2933",
};

function parseCsv(text) {
  const rows = [];
  let row = [];
  let field = "";
  let inQuotes = false;
  if (text.charCodeAt(0) === 0xfeff) text = text.slice(1);

  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    const next = text[i + 1];
    if (inQuotes) {
      if (ch === '"' && next === '"') {
        field += '"';
        i += 1;
      } else if (ch === '"') {
        inQuotes = false;
      } else {
        field += ch;
      }
      continue;
    }
    if (ch === '"') {
      inQuotes = true;
    } else if (ch === ",") {
      row.push(field);
      field = "";
    } else if (ch === "\n") {
      row.push(field);
      rows.push(row);
      row = [];
      field = "";
    } else if (ch !== "\r") {
      field += ch;
    }
  }
  if (field.length || row.length) {
    row.push(field);
    rows.push(row);
  }
  const headers = rows.shift() ?? [];
  return rows.filter((r) => r.length).map((r) => {
    const obj = {};
    headers.forEach((h, idx) => {
      obj[h] = r[idx] ?? "";
    });
    return obj;
  });
}

function pct(value, total) {
  return total ? value / total : 0;
}

function num(value) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

function truncate(text, length = 120) {
  const s = String(text ?? "").replace(/\s+/g, " ").trim();
  return s.length > length ? `${s.slice(0, length - 1)}…` : s;
}

function a1(col, row) {
  let letters = "";
  let c = col;
  while (c > 0) {
    const mod = (c - 1) % 26;
    letters = String.fromCharCode(65 + mod) + letters;
    c = Math.floor((c - mod) / 26);
  }
  return `${letters}${row}`;
}

function writeTable(sheet, startCell, headers, rows, tableName, options = {}) {
  const matrix = [headers, ...rows];
  const [colLetters, rowText] = startCell.match(/^([A-Z]+)(\d+)$/).slice(1);
  const startRow = Number(rowText);
  const startCol = colLetters.split("").reduce((acc, ch) => acc * 26 + ch.charCodeAt(0) - 64, 0);
  const endCell = a1(startCol + headers.length - 1, startRow + matrix.length - 1);
  sheet.getRange(`${startCell}:${endCell}`).values = matrix;
  const range = sheet.getRange(`${startCell}:${endCell}`);
  range.format = {
    font: { color: palette.text, size: 10 },
    borders: { color: palette.border, style: "continuous", weight: "thin" },
    wrapText: options.wrap ?? false,
    verticalAlignment: "top",
  };
  sheet.getRange(`${startCell}:${a1(startCol + headers.length - 1, startRow)}`).format = {
    fill: options.headerFill ?? palette.navy,
    font: { color: "#FFFFFF", bold: true, size: 10 },
    horizontalAlignment: "center",
    verticalAlignment: "middle",
    wrapText: true,
  };
  const table = sheet.tables.add(`${startCell}:${endCell}`, true, tableName);
  table.style = options.tableStyle ?? "TableStyleMedium2";
  table.showFilterButton = true;
  return { range, table, endCell, startRow, startCol, rowCount: rows.length, colCount: headers.length };
}

function setWidths(sheet, widths) {
  widths.forEach(([range, width]) => {
    sheet.getRange(range).format.columnWidth = width;
  });
}

function styleTitle(sheet, range, title, subtitle = "") {
  sheet.getRange(range).merge();
  sheet.getRange(range).values = [[title]];
  sheet.getRange(range).format = {
    fill: palette.navy,
    font: { color: "#FFFFFF", bold: true, size: 16 },
    horizontalAlignment: "center",
    verticalAlignment: "middle",
  };
  if (subtitle) {
    sheet.getRange("A2:H2").merge();
    sheet.getRange("A2:H2").values = [[subtitle]];
    sheet.getRange("A2:H2").format = {
      fill: palette.lightBlue,
      font: { color: palette.text, size: 10 },
      horizontalAlignment: "center",
      verticalAlignment: "middle",
      wrapText: true,
    };
  }
}

function card(sheet, range, label, value, fill) {
  const [topLeft, bottomRight] = range.split(":");
  sheet.getRange(range).merge();
  sheet.getRange(range).values = [[`${label}\n${value}`]];
  sheet.getRange(range).format = {
    fill,
    font: { color: palette.text, bold: true, size: 12 },
    horizontalAlignment: "center",
    verticalAlignment: "middle",
    wrapText: true,
    borders: { color: palette.border, style: "continuous", weight: "thin" },
  };
  sheet.getRange(`${topLeft}:${bottomRight}`).format.rowHeight = 42;
}

const analysis = JSON.parse(await fs.readFile(analysisPath, "utf8"));
const comments = parseCsv(await fs.readFile(classifiedCsvPath, "utf8"));

const workbook = Workbook.create();
const overview = workbook.worksheets.add("总览");
const platformSheet = workbook.worksheets.add("平台情绪汇总");
const categorySheet = workbook.worksheets.add("主题分类汇总");
const postSheet = workbook.worksheets.add("重点帖子");
const overbuiltSheet = workbook.worksheets.add("规模过量负面");
const detailSheet = workbook.worksheets.add("评论明细");

styleTitle(
  overview,
  "A1:H1",
  "重庆东站用户评论情绪分析汇总",
  "数据来源：小红书、抖音、快手、微博；快照时间：2026-05-29 13:16:31；说明：当前抓取快照，后续继续抓取后可再次刷新。"
);
overview.getRange("A1:H1").format.rowHeight = 30;
overview.getRange("A2:H2").format.rowHeight = 32;

const summary = analysis.summary;
card(overview, "A4:B5", "评论总数", summary.total, palette.lightBlue);
card(overview, "C4:D5", "覆盖帖子", summary.unique_posts, palette.lightGreen);
card(overview, "E4:F5", "正面占比", `${summary.sentiment_pct["正面"]}%`, palette.lightGreen);
card(overview, "G4:H5", "负面/质疑占比", `${summary.sentiment_pct["负面/质疑"]}%`, palette.lightRed);
card(overview, "A7:B8", "规模过量负面", summary.scale_overbuilt_negative, palette.lightAmber);
card(overview, "C7:D8", "规模过量占比", `${summary.scale_overbuilt_negative_pct}%`, palette.lightAmber);
card(overview, "E7:F8", "一级评论", summary.by_level["1"], palette.gray);
card(overview, "G7:H8", "二级评论", summary.by_level["2"], palette.gray);

overview.getRange("A10:H10").merge();
overview.getRange("A10:H10").values = [["核心结论"]];
overview.getRange("A10:H10").format = {
  fill: palette.teal,
  font: { color: "#FFFFFF", bold: true, size: 12 },
  horizontalAlignment: "left",
};
overview.getRange("A11:H14").values = [
  ["1", "整体舆论以中性讨论和正面惊叹为主，负面/质疑占比不高，但主题非常集中。", "", "", "", "", "", ""],
  ["2", "正面主要集中在“震撼、漂亮、未来感、基建强、城市自豪”。", "", "", "", "", "", ""],
  ["3", "负面核心并非单纯否定重庆东站，而是质疑“站房是否过大、客流是否匹配、换乘是否方便、资源是否浪费”。", "", "", "", "", "", ""],
  ["4", "当前样本偏向快手，小红书和抖音评论仍偏少，最终结论需要随抓取进度刷新。", "", "", "", "", "", ""],
];
overview.getRange("B11:H14").merge(true);
overview.getRange("A11:H14").format = {
  fill: "#FFFFFF",
  font: { color: palette.text, size: 10 },
  wrapText: true,
  borders: { color: palette.border, style: "continuous", weight: "thin" },
  verticalAlignment: "top",
};

const sentimentRows = Object.entries(summary.by_sentiment).map(([name, count]) => [name, count, pct(count, summary.total)]);
writeTable(overview, "A16", ["情绪", "评论数", "占比"], sentimentRows, "OverviewSentiment", { headerFill: palette.blue });
overview.getRange("C17:C20").format.numberFormat = "0.0%";
const platformRowsOverview = Object.entries(summary.by_platform).map(([name, count]) => [name, count, pct(count, summary.total)]);
writeTable(overview, "E16", ["平台", "评论数", "占比"], platformRowsOverview, "OverviewPlatform", { headerFill: palette.blue });
overview.getRange("G17:G20").format.numberFormat = "0.0%";

overview.getRange("A22:D26").values = [
  ["图表数据", "正面", "中性/信息性", "负面/质疑"],
  ["评论数", summary.by_sentiment["正面"] ?? 0, summary.by_sentiment["中性/信息性"] ?? 0, summary.by_sentiment["负面/质疑"] ?? 0],
  ["", "", "", ""],
  ["平台", "正面", "中性/信息性", "负面/质疑"],
  ...Object.entries(analysis.platform_sentiment).map(([name, values]) => [name, values["正面"] ?? 0, values["中性/信息性"] ?? 0, values["负面/质疑"] ?? 0]),
];
overview.getRange("A22:D29").format = {
  fill: "#FFFFFF",
  font: { color: palette.text, size: 9 },
  borders: { color: palette.border, style: "continuous", weight: "thin" },
};
const chart1 = overview.charts.add("columnClustered", overview.getRange("A22:D23"));
chart1.title = "整体情绪分布";
chart1.yAxis = { numberFormatCode: "0" };
chart1.setPosition("J3", "Q15");
const chart2 = overview.charts.add("barClustered", overview.getRange("A25:D29"));
chart2.title = "各平台情绪对比";
chart2.yAxis = { numberFormatCode: "0" };
chart2.setPosition("J17", "Q32");
overview.getRange("A22:D29").format.font.color = "#A0AEC0";

const platformHeaders = ["平台", "评论总数", "正面", "正面占比", "中性/信息性", "中性占比", "负面/质疑", "负面占比", "混合/争议", "规模过量负面"];
const platformRows = Object.entries(analysis.platform_sentiment).map(([name, values]) => {
  const total = Object.values(values).reduce((sum, value) => sum + value, 0);
  return [
    name,
    total,
    values["正面"] ?? 0,
    pct(values["正面"] ?? 0, total),
    values["中性/信息性"] ?? 0,
    pct(values["中性/信息性"] ?? 0, total),
    values["负面/质疑"] ?? 0,
    pct(values["负面/质疑"] ?? 0, total),
    values["混合/争议"] ?? 0,
    analysis.platform_scale_overbuilt_negative[name] ?? 0,
  ];
});
styleTitle(platformSheet, "A1:J1", "平台情绪汇总");
writeTable(platformSheet, "A3", platformHeaders, platformRows, "PlatformSentiment", { headerFill: palette.navy });
platformSheet.getRange("D4:D7").format.numberFormat = "0.0%";
platformSheet.getRange("F4:F7").format.numberFormat = "0.0%";
platformSheet.getRange("H4:H7").format.numberFormat = "0.0%";

const categoryHeaders = ["主题", "评论数", "占比", "正面", "中性/信息性", "负面/质疑", "混合/争议"];
const categoryRows = Object.entries(analysis.categories)
  .sort((a, b) => b[1].total - a[1].total)
  .map(([name, values]) => [
    name,
    values.total ?? 0,
    (values.pct ?? 0) / 100,
    values["正面"] ?? 0,
    values["中性/信息性"] ?? 0,
    values["负面/质疑"] ?? 0,
    values["混合/争议"] ?? 0,
  ]);
styleTitle(categorySheet, "A1:G1", "主题分类汇总");
writeTable(categorySheet, "A3", categoryHeaders, categoryRows, "CategorySummary", { headerFill: palette.teal });
categorySheet.getRange(`C4:C${3 + categoryRows.length}`).format.numberFormat = "0.0%";

const postHeaders = ["平台", "内容ID", "评论数", "正面", "中性/信息性", "负面/质疑", "负面占比", "规模过量负面", "规模过量占比", "标题", "链接"];
const postRows = analysis.top_posts_by_total.map((p) => [
  p.platform,
  p.content_id,
  p.total,
  p.positive,
  p.neutral,
  p.negative,
  p.negative_pct / 100,
  p.scale_overbuilt_negative,
  p.scale_overbuilt_pct / 100,
  truncate(p.title, 180),
  p.url,
]);
styleTitle(postSheet, "A1:K1", "重点帖子汇总");
writeTable(postSheet, "A3", postHeaders, postRows, "TopPosts", { headerFill: palette.blue, wrap: true });
postSheet.getRange(`G4:G${3 + postRows.length}`).format.numberFormat = "0.0%";
postSheet.getRange(`I4:I${3 + postRows.length}`).format.numberFormat = "0.0%";

const overbuiltComments = comments
  .filter((r) => r.scale_overbuilt_negative === "是")
  .sort((a, b) => num(b.comment_like_count) - num(a.comment_like_count));
const overbuiltHeaders = ["平台", "情绪", "点赞数", "评论层级", "评论内容", "帖子标题", "链接"];
const overbuiltRows = overbuiltComments.map((r) => [
  r.platform_name,
  r.sentiment,
  num(r.comment_like_count),
  r.comment_level,
  r.comment_content,
  truncate(r.content_title, 160),
  r.content_url,
]);
styleTitle(overbuiltSheet, "A1:G1", "规模过量/资源浪费负面评论");
writeTable(overbuiltSheet, "A3", overbuiltHeaders, overbuiltRows, "OverbuiltNegative", { headerFill: palette.red, wrap: true });

const detailHeaders = [
  "平台",
  "内容ID",
  "评论层级",
  "情绪",
  "主题分类",
  "规模过量负面",
  "点赞数",
  "IP属地",
  "评论内容",
  "帖子标题",
  "链接",
];
const detailRows = comments.map((r) => [
  r.platform_name,
  r.content_id,
  r.comment_level,
  r.sentiment,
  r.categories,
  r.scale_overbuilt_negative,
  num(r.comment_like_count),
  r.comment_ip_location,
  r.comment_content,
  r.content_title,
  r.content_url,
]);
styleTitle(detailSheet, "A1:K1", "评论明细");
writeTable(detailSheet, "A3", detailHeaders, detailRows, "CommentDetails", { headerFill: palette.navy, wrap: true, tableStyle: "TableStyleMedium9" });

for (const sheet of [overview, platformSheet, categorySheet, postSheet, overbuiltSheet, detailSheet]) {
  sheet.freezePanes.freezeRows(3);
  sheet.getUsedRange().format.font.name = "Microsoft YaHei";
}

setWidths(overview, [
  ["A:A", 10], ["B:B", 24], ["C:C", 10], ["D:D", 18], ["E:E", 12], ["F:F", 18], ["G:G", 12], ["H:H", 18],
  ["J:Q", 14],
]);
setWidths(platformSheet, [["A:A", 14], ["B:J", 13]]);
setWidths(categorySheet, [["A:A", 28], ["B:G", 14]]);
setWidths(postSheet, [["A:A", 10], ["B:B", 22], ["C:I", 12], ["J:J", 44], ["K:K", 40]]);
setWidths(overbuiltSheet, [["A:D", 12], ["E:E", 56], ["F:F", 44], ["G:G", 40]]);
setWidths(detailSheet, [["A:A", 10], ["B:B", 22], ["C:H", 12], ["I:I", 56], ["J:J", 48], ["K:K", 40]]);

for (const sheet of [postSheet, overbuiltSheet, detailSheet]) {
  sheet.getRange("A:K").format.verticalAlignment = "top";
}
overbuiltSheet.getRange(`E4:E${3 + overbuiltRows.length}`).format.wrapText = true;
detailSheet.getRange(`I4:J${3 + detailRows.length}`).format.wrapText = true;

await fs.mkdir(exportDir, { recursive: true });
const errors = await workbook.inspect({
  kind: "match",
  searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A",
  options: { useRegex: true, maxResults: 50 },
  summary: "formula error scan",
});
console.log(errors.ndjson);

await workbook.render({ sheetName: "总览", range: "A1:Q32", scale: 1, format: "png" });
await workbook.render({ sheetName: "平台情绪汇总", range: "A1:J10", scale: 1, format: "png" });
await workbook.render({ sheetName: "主题分类汇总", range: "A1:G16", scale: 1, format: "png" });
await workbook.render({ sheetName: "重点帖子", range: "A1:K16", scale: 1, format: "png" });
await workbook.render({ sheetName: "规模过量负面", range: "A1:G20", scale: 1, format: "png" });
await workbook.render({ sheetName: "评论明细", range: "A1:K18", scale: 1, format: "png" });

const output = await SpreadsheetFile.exportXlsx(workbook);
await output.save(outputPath);
console.log(outputPath);
