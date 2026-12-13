#!/usr/bin/env python3
"""每月 3 日：補上個月的河流圖月資料，交給 update_live.py monthly。只用證交所 OpenAPI 和本站自己累積的資料。
  - 最高、最低、加權平均價：OpenAPI 上市個股月成交資訊（FMSRFK_ALL）；月份對不上時，改用本站每天累積的月資料（data/u/m）
  - 季快照（1、4、7、10 月）：update_live.py daily 每天會覆寫當月的快照，月底那天的就留下來，這裡不用再抓
  - ETF 除息：data/u/exdiv.json（daily.py 依 OpenAPI 除權除息預告表計算）
  - 加權指數：本站累積的每日指數（data/hist/daily-k.json）＋大盤本益比（data/hist/mkt-pe.json）
在 GitHub Actions 上跑（.github/workflows/monthly.yml）。"""
import datetime, json, pathlib, subprocess, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import openapi as oa

ROOT = pathlib.Path(__file__).resolve().parent.parent
codes = list(json.loads((ROOT / "bands.json").read_text(encoding="utf-8")).keys())
tz = datetime.timezone(datetime.timedelta(hours=8))
first = datetime.datetime.now(tz).date().replace(day=1)
last = first - datetime.timedelta(days=1)          # 上個月最後一天
ym = f"{last:%Y-%m}"
inp = {"ym": ym, "rows": {}}

m, stats = oa.month_stats()
print("FMSRFK_ALL 月份", m, len(stats), "筆", flush=True)
if m == ym:
    for c in codes:
        if c in stats and c != "TAIEX":
            inp["rows"][c] = dict(stats[c])
um = ROOT / "data" / "u" / "m" / f"{ym}.twse.json"
if um.exists():  # 備援：本站每天累積的月資料，月均價＝成交金額 ÷ 成交股數
    rows = json.loads(um.read_text(encoding="utf-8")).get("rows", {})
    for c in codes:
        x = rows.get(c)
        if c not in inp["rows"] and x and x[3]:
            inp["rows"][c] = {"high": x[0], "low": x[1], "avg": round(x[2] / x[3], 2), "source": "本站累積的每日行情（證交所 OpenAPI）"}
K = json.loads((ROOT / "data" / "hist" / "daily-k.json").read_text(encoding="utf-8")).get("items", {}) if (ROOT / "data" / "hist" / "daily-k.json").exists() else {}
for c in codes:  # ETF 等不在月資料裡的：用本站累積的每日 K
    bars = [b for b in K.get(c, []) if b[0][:7] == ym]
    if c not in inp["rows"] and bars and c != "TAIEX":
        inp["rows"][c] = {"high": max(b[2] for b in bars), "low": min(b[3] for b in bars), "avg": round(sum(b[4] for b in bars) / len(bars), 2),
                          "source": "本站累積的每日收盤平均（證交所 OpenAPI）"}

ev = json.loads((ROOT / "data" / "u" / "exdiv.json").read_text(encoding="utf-8")).get("events", {}) if (ROOT / "data" / "u" / "exdiv.json").exists() else {}
for c in [c for c in codes if c.startswith("0")]:
    for e in ev.get(c, []):
        if e["date"][:7] == ym and e.get("v") and "息" in str(e.get("t") or "息"):
            inp["rows"].setdefault(c, {}).setdefault("divs", []).append({"date": e["date"], "cash": e["v"]})
print("ETF 除息", {c: inp["rows"].get(c, {}).get("divs") for c in codes if c.startswith("0")}, flush=True)

if "TAIEX" in codes:
    bars = [b for b in K.get("TAIEX", []) if b[0][:7] == ym and b[4]]
    if bars:
        inp["rows"]["TAIEX"] = {"high": max(b[2] or b[4] for b in bars), "low": min(b[3] or b[4] for b in bars),
                                "avg": round(sum(b[4] for b in bars) / len(bars), 2)}
    mp = ROOT / "data" / "hist" / "mkt-pe.json"
    if mp.exists():
        mk = [r for r in json.loads(mp.read_text(encoding="utf-8")).get("monthly", []) if r["ym"] == ym]
        if mk:
            inp["rows"].setdefault("TAIEX", {})["mkt"] = mk[0]
    print("TAIEX", inp["rows"].get("TAIEX"), flush=True)
print(ym, "月資料", len(inp["rows"]), "/", len(codes), flush=True)
p = pathlib.Path("/tmp/in.json"); p.write_text(json.dumps(inp, ensure_ascii=False), encoding="utf-8")
subprocess.run([sys.executable, str(ROOT / "tools" / "update_live.py"), "monthly", str(p)], check=True)
