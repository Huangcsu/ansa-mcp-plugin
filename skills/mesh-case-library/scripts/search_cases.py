"""Offline, read-only mesh case lookup. Python 3.10+, no model or database access."""
import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALIASES = (
    ("o-grid", "ogrid", "孔环", "孔周环带"),
    ("加强筋", "加强肋", "筋板"),
    ("共节点", "共用节点", "共形连接"),
    ("五面体", "cpenta", "棱柱单元"),
    ("镜像", "反射", "reflect"),
    ("旋转", "周期", "扇区"),
    ("双耳", "双耳板", "双耳支架"),
    ("三通", "t形交汇", "t型交汇"),
    ("圆角", "圆弧过渡", "fillet"),
    ("侧面连接不足", "侧面连接报错", "侧面接不到源面环"),
    ("孔间桥", "孔间狭区", "孔间韧带"),
)


def normalize(value):
    value = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"[\s.,:，。_’'/-]+", "", value)


def variants(token):
    key = normalize(token)
    for group in ALIASES:
        names = {normalize(name) for name in group}
        if key in names:
            return [key, *sorted(names - {key})]
    return [key]


def score(row, tokens):
    fields = [(normalize(row["title"]), 5)]
    fields.extend((normalize(t), 6) for t in row["features"])
    fields.extend((normalize(t), 8) for t in row["terms"])
    hits = []
    points = 0
    for token in tokens:
        # Prefer the actual phrase, then aliases. An error pasted with a face ID
        # can contain a stable substring from the diagnostic vocabulary.
        weight = max((base + 5 * (q == text) - 2 * (i > 0)
                      for i, q in enumerate(variants(token)) for text, base in fields
                      if q and (q in text or (len(text) >= 3 and text in q))), default=0)
        if weight:
            hits.append(token)
            points += weight
    return hits, points


def render_index(rows):
    lines = ["# 网格工程案例目录", "", "[使用说明](../SKILL.md) · [从几何开始](../features.md) · [工具与证据](../transfer.md)"]
    for kind in ("方法", "诊断", "实践", "教学"):
        lines += ["", f"## {kind}", "", "| 编号与主题 | 阶段 | 特征 |", "|---|---|---|"]
        for r in rows:
            if r["kind"] == kind:
                lines.append(f"| [{r['id']} {r['title']}](../{r['path']}) | {'、'.join(r['stages'])} | {'、'.join(r['features'])} |")
    return "\n".join(lines)


def main():
    rows = json.loads((ROOT / "index/catalog.json").read_text(encoding="utf-8"))
    ids = {r["id"]: r for r in rows}
    parser = argparse.ArgumentParser(description="离线查阅网格工程案例。多个特征按命中数排序，阶段和类别严格筛选。")
    parser.add_argument("query", nargs="*", help="关键词或带引号的错误原文")
    parser.add_argument("--features", nargs="+", default=[])
    parser.add_argument("--problem", default="")
    parser.add_argument("--stage", choices=sorted({s for r in rows for s in r["stages"]}))
    parser.add_argument("--kind", choices=sorted({r["kind"] for r in rows}))
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--json", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--read", type=str.upper, choices=None, metavar="ID")
    mode.add_argument("--related", type=str.upper, metavar="ID")
    mode.add_argument("--index", action="store_true", help="输出完整 Markdown 目录")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit 必须为正整数")
    if args.index:
        print(render_index(rows))
        return
    key = args.read or args.related
    if key and key not in ids:
        parser.error("找不到该编号，请查 index/README.md")
    if args.read:
        row = ids[key]
        body = (ROOT / row["path"]).read_text(encoding="utf-8")
        print(json.dumps({**row, "body": body}, ensure_ascii=False) if args.json else body.rstrip())
        return
    tokens = list(dict.fromkeys(t for t in [*args.query, *args.features, args.problem] if normalize(t)))
    if args.related:
        rows = [ids[i] for i in ids[key]["related"]]
    out = []
    for row in rows:
        if args.stage and args.stage not in row["stages"]:
            continue
        if args.kind and args.kind != row["kind"]:
            continue
        hits, points = score(row, tokens)
        if tokens and not hits:
            continue
        out.append({**row, "hits": hits, "score": points})
    if tokens:
        out.sort(key=lambda r: (-len(r["hits"]), -r["score"], r["kind"] != "诊断"))
    out = out[:args.limit]
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif not out:
        print("没有匹配项。检查阶段，或拆成更短的几何词与报错片段。")
    else:
        for row in out:
            print(f"{row['id']} [{row['kind']}] {row['title']}  {row['path']}")
            print("  阶段", "/".join(row["stages"]), " 命中", "、".join(row["hits"]) or "目录",
                  " 关联", " ".join(row["related"]))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
