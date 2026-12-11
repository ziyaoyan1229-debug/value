#!/usr/bin/env python3
"""全部上市櫃股票的每日行情（給網站「任何股票都能查」用），每天盤後由 daily.yml 跑：
  python3 tools/univ_hist.py twse     （上市：證交所 OpenAPI 上市個股日成交資訊 STOCK_DAY_ALL、本益比 BWIBBU_ALL）
  python3 tools/univ_hist.py tpex     （上櫃：櫃買中心 OpenAPI 上櫃股票收盤行情、本益比）
OpenAPI 只有最新一個交易日，所以每天把那一天併進當月的檔案：data/u/m/{年-月}.{市場}.json
  rows[代號] = [最高, 最低, 成交金額, 成交股數, 月底收盤, 名稱]   → 月均價＝成交金額 ÷ 成交股數（和證交所「加權平均價」同算法）
  1、4、7、10 月另外存月底那天的本益比、淨值比、殖利率（河流圖的季快照）
  每天的收盤（closes）也存，給近 20 日走勢、個股比較的起點價用
排程沒跑到的交易日就沒有資料（OpenAPI 不能查過去的日期），不補抓網頁。
只收 4 位數字代號的普通股（不含 ETF、權證、特別股）。2021～2026/12 的歷史月份是之前整理好的，不會重抓。
"""
import datetime, json, pathlib, re, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import openapi as oa

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "u" / "m"
OUT.mkdir(parents=True, exist_ok=True)
mkt = sys.argv[1]
tz = datetime.timezone(datetime.timedelta(hours=8))
today = datetime.datetime.now(tz).date()
STOCK = re.compile(r"^[1-9]\d{3}$")
QDAY, Q = oa.twse_quotes() if mkt == "twse" else oa.tpex_quotes()
RDAY, R = oa.twse_ratios() if mkt == "twse" else oa.tpex_ratios()
print(mkt, "OpenAPI 行情日期", QDAY, len(Q), "筆；本益比日期", RDAY, len(R), "筆", flush=True)
if not QDAY:
    print("抓不到行情，這次不更新")
    sys.exit(0)
day = datetime.date.fromisoformat(QDAY)
first = day.replace(day=1)
nxt = (first.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
p = OUT / f"{first:%Y-%m}.{mkt}.json"
o = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
days = list(o.get("days") or [])
if QDAY in days:
    print("這一天已經併過了", QDAY)
    sys.exit(0)
rows = {c: list(x) for c, x in (o.get("rows") or {}).items()}
closes = {c: {d: v for d, v in zip(days, arr) if v} for c, arr in (o.get("closes") or {}).items()}
days.append(QDAY); days.sort()
latest = QDAY == days[-1]
for c, q in Q.items():
    if not STOCK.match(c):
        continue
    cl, h, l, v, a = q["close"], q["high"], q["low"], q["shares"], q["amount"]
    if not (cl and h and l and v and a):
        continue
    x = rows.get(c)
    if x is None:
        rows[c] = [h, l, a, v, cl, q["name"]]
    else:
        x[0] = max(x[0], h); x[1] = min(x[1], l); x[2] += a; x[3] += v
        if latest:
            x[4] = cl; x[5] = q["name"]
    closes.setdefault(c, {})[QDAY] = cl
out = {"ym": f"{first:%Y-%m}", "market": mkt, "days": days, "complete": False,
       "rows": {c: [x[0], x[1], round(x[2]), round(x[3]), x[4], x[5]] for c, x in rows.items()},
       "closes": {c: [v.get(d) for d in days] for c, v in closes.items()}}
for k in ("pe", "peDate"):
    if k in o:
        out[k] = o[k]
pe = {c: v + [None] for c, v in R.items() if STOCK.match(c)} if RDAY == QDAY else None
if pe:
    out["peNow"], out["peNowDate"] = pe, QDAY
    if first.month in (1, 4, 7, 10):  # 季快照：這個月最後一個有資料的交易日會蓋掉前面的
        out["pe"], out["peDate"] = pe, QDAY
elif "peNow" in o:
    out["peNow"], out["peNowDate"] = o["peNow"], o.get("peNowDate")
p.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
print(p.name, "交易日", len(days), "股票", len(rows), "本益比", len(pe or {}), flush=True)
# 上個月：這個月開始有資料，就把上個月標成完成
prev = OUT / f"{(first - datetime.timedelta(days=1)):%Y-%m}.{mkt}.json"
if prev.exists():
    po = json.loads(prev.read_text(encoding="utf-8"))
    if not po.get("complete"):
        po["complete"] = True
        po.pop("redo", None)
        prev.write_text(json.dumps(po, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print("上個月標成完成", prev.name)
