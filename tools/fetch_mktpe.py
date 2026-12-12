#!/usr/bin/env python3
"""大盤本益比、淨值比、殖利率：用證交所 OpenAPI 自己算，寫到 data/hist/mkt-pe.json（每個月一列）。
每天盤後跑（daily.yml）：OpenAPI 只有最新一個交易日，所以每天覆寫「當月」那一列，月底最後一個交易日的就留下來。
2021～2026/11 的月份是之前整理好的，不會重抓。
算法（市值加權，跟證交所月報同一種口徑）：
  市值 = 收盤價 × 已發行普通股數（公司基本資料 t187ap03_L）
  大盤本益比 = 全部市值 ÷ Σ(市值 ÷ 個股本益比)，個股本益比空白（虧損）的不算盈餘
  大盤淨值比 = 全部市值 ÷ Σ(市值 ÷ 個股淨值比)；殖利率 = Σ(市值 × 個股殖利率) ÷ 全部市值
  隱含每股盈餘（點）= 當天加權指數 ÷ 大盤本益比
"""
import json, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import openapi as oa

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "hist" / "mkt-pe.json"
co = oa.twse("opendata/t187ap03_L")
skey = next((k for k in (co[0] if co else {}) if "已發行普通股數" in k), None)
shares = {r["公司代號"]: oa.num(r[skey]) for r in co} if skey else {}
qday, q = oa.twse_quotes()
rday, rt = oa.twse_ratios()
iday, ix = oa.taiex()
print("shares", len(shares), "行情", qday, "本益比", rday, "指數", iday, flush=True)
if not (shares and qday and qday == rday == iday and ix and ix["close"]):
    print("資料日期對不上或抓不到，這次不算")
    sys.exit(0)
cap = earn = book = div = 0.0; n = 0
for c, (pe, pb, dy) in rt.items():
    p, s = (q.get(c) or {}).get("close"), shares.get(c)
    if not p or not s:
        continue
    m = p * s; n += 1; cap += m
    if pe and pe > 0: earn += m / pe
    if pb and pb > 0: book += m / pb
    if dy is not None: div += m * dy / 100
if not (cap and earn and book):
    sys.exit(0)
x = {"n": n, "cap": round(cap / 1e6), "pe": round(cap / earn, 2), "pb": round(cap / book, 2), "yield": round(div / cap * 100, 2),
     "ym": qday[:7], "date": qday, "taiex": ix["close"]}
x["eps"] = round(x["taiex"] / x["pe"], 2)
doc = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {"code": "TAIEX", "method": "市值加權大盤本益比（自算，可對證交所月報）", "monthly": []}
rows = {r["ym"]: r for r in doc.get("monthly", [])}
rows[x["ym"]] = x
doc["monthly"] = [rows[k] for k in sorted(rows)]
doc["source"] = "臺灣證券交易所 OpenAPI：個股日本益比、殖利率及股價淨值比（BWIBBU_ALL）、上市個股日成交資訊（STOCK_DAY_ALL）、公司基本資料（t187ap03_L）已發行普通股數、每日收盤行情（MI_INDEX）"
OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
print(x)
