#!/usr/bin/env python3
"""含息報酬用的資料，寫到 divhist.json（網頁的個股比較用）。只用證交所 OpenAPI 和本站自己累積的資料：
- 網站內建股票、ETF 的除權息還原因子：data/u/exdiv.json（daily.py 每天依 OpenAPI 除權除息預告表計算，舊的歷史保留）
- 加權指數的含息版本：OpenAPI「發行量加權股價報酬指數」MFI94U（只有本月），併進舊資料的月平均、最高、最低和每日值
用法：python3 tools/fetch_divhist.py   （GitHub Actions：fund.yml）
"""
import datetime, json, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import openapi as oa

ROOT = pathlib.Path(__file__).resolve().parent.parent
tz = datetime.timezone(datetime.timedelta(hours=8))
codes = set(json.loads((ROOT / "bands.json").read_text(encoding="utf-8")).keys())
p = ROOT / "divhist.json"
old = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
ep = ROOT / "data" / "u" / "exdiv.json"
allev = json.loads(ep.read_text(encoding="utf-8")).get("events", {}) if ep.exists() else {}
events = dict(old.get("events", {}))
for c in codes:
    m = {e["date"]: e for e in events.get(c, [])}
    for e in allev.get(c, []):
        m[e["date"]] = e
    if m:
        events[c] = [m[k] for k in sorted(m)]
tr_m = dict((old.get("tr") or {}).get("monthly", {}))
tr_d = {d: v for d, v in (old.get("tr") or {}).get("daily", [])}
new = oa.total_return_month()
for d, v in new:
    tr_d[d] = v
for ymk in sorted({d[:7] for d, _ in new}):
    vals = [v for d, v in tr_d.items() if d[:7] == ymk]
    tr_m[ymk] = {"avg": round(sum(vals) / len(vals), 2), "high": max(vals), "low": min(vals)}
print("報酬指數本月", len(new), "天", flush=True)
out = {"updated": datetime.datetime.now(tz).strftime("%Y-%m-%d %H:%M"),
       "source": "臺灣證券交易所 OpenAPI「除權除息預告表」（還原因子由本站用前一日收盤計算；2026/12/11 以前取自證交所除權除息計算結果表）、「發行量加權股價報酬指數」",
       "events": events, "tr": {"monthly": tr_m, "daily": [list(x) for x in sorted(tr_d.items())][-400:]}, "split": old.get("split", {})}
p.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
print("股票", len(events), "事件", sum(len(v) for v in events.values()), "報酬指數月數", len(tr_m))
