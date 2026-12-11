#!/usr/bin/env python3
"""盤後資料：只用證交所 OpenAPI（開放資料），整理網站內建股票的收盤、本益比，交給 update_live.py daily。
在 GitHub Actions 上跑（.github/workflows/daily.yml，傍晚與隔天清晨各一次；OpenAPI 更新時間不固定，同一天的資料重複跑不會重複處理）。
OpenAPI 只給「最新一個交易日」，所以：
  - 交易日以資料本身的日期為準（不再假設是今天）
  - 網站內建股票與加權指數的每日開高低收，自己累積在 data/hist/daily-k.json（K 線圖、個股比較的起點價用）
  - 除權除息預告（TWT48U_ALL）累積在 data/u/exdiv-notice.json；除息當天用前一天收盤算還原因子，寫進 data/u/exdiv.json
數字照證交所原樣，抓不到就跳過，不補、不估。"""
import datetime, json, os, pathlib, subprocess, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import openapi as oa

ROOT = pathlib.Path(__file__).resolve().parent.parent
codes = set(json.loads((ROOT / "bands.json").read_text(encoding="utf-8")).keys())
tz = datetime.timezone(datetime.timedelta(hours=8))
today = datetime.datetime.now(tz).date()
KP = ROOT / "data" / "hist" / "daily-k.json"
KEEP = 400  # 每檔保留最近 400 個交易日（約一年半）


def load(p, default):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def save(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


day, quotes = oa.twse_quotes()
pday, ratios = oa.twse_ratios()
iday, ix = oa.taiex()
inp = {"today": f"{today:%Y-%m-%d}", "date": day, "rows": {}}
print("資料日期：行情", day, "本益比", pday, "指數", iday, flush=True)

for c in codes:
    q = quotes.get(c)
    if not q:
        continue
    row = {"open": q["open"], "high": q["high"], "low": q["low"], "close": q["close"], "change": q["change"], "volume_shares": q["shares"]}
    if pday == day and c in ratios:
        pe, pb, dy = ratios[c]
        row.update({"pe": pe, "pb": pb, "yield": dy, "report": None})
    inp["rows"][c] = row
if "TAIEX" in codes and ix and iday == day:
    inp["rows"]["TAIEX"] = {"close": ix["close"], "change": ix["change"]}

# 每日開高低收：自己累積（OpenAPI 不能查過去的日期）
K = load(KP, {"source": "臺灣證券交易所 OpenAPI：上市個股日成交資訊（STOCK_DAY_ALL）、發行量加權股價指數歷史資料（MI_5MINS_HIST）", "items": {}})
if day:
    for c, r in inp["rows"].items():
        if c == "TAIEX":
            continue
        bars = [b for b in K["items"].get(c, []) if b[0] != day]
        v = r.get("volume_shares")
        bars.append([day, r.get("open"), r.get("high"), r.get("low"), r["close"], round(v / 1000) if v else 0])
        K["items"][c] = sorted(bars)[-KEEP:]
if "TAIEX" in codes:  # 指數：本月每天都有，整個月併進去
    bars = {b[0]: b for b in K["items"].get("TAIEX", [])}
    for x in oa.taiex_month():
        bars[x["date"]] = [x["date"], x["o"], x["h"], x["l"], x["c"], 0]
    if bars:
        K["items"]["TAIEX"] = sorted(bars.values())[-KEEP:]
K["updated"] = datetime.datetime.now(tz).strftime("%Y-%m-%d %H:%M")
save(KP, K)


# 個股比較的漲跌起點：1、3、5 年前那天（遇假日往前找 7 天）的收盤，用本站自己存的資料（K 線檔、全部股票的月資料）
def month_closes(ymk):
    out = {}
    p = ROOT / "data" / "u" / "m" / f"{ymk}.twse.json"
    if p.exists():
        o = json.loads(p.read_text(encoding="utf-8"))
        for c, arr in (o.get("closes") or {}).items():
            if c in codes:
                out[c] = {d: v for d, v in zip(o["days"], arr) if v}
    return out


def closes_on(target):
    for k in range(8):
        d = (target - datetime.timedelta(days=k)).isoformat()
        got = {c: b[4] for c, bars in K["items"].items() for b in bars if b[0] == d and b[4]}
        for c, m in month_closes(d[:7]).items():
            if d in m:
                got.setdefault(c, m[d])
        if len(got) >= max(1, len(codes) // 2):
            return {"date": d, "closes": got}
    # 舊月份沒有每天的收盤：改用前一個月最後一個交易日的收盤（月資料裡的月底收盤），網頁會寫出實際日期
    prev = (target.replace(day=1) - datetime.timedelta(days=1)).strftime("%Y-%m")
    p = ROOT / "data" / "u" / "m" / f"{prev}.twse.json"
    if p.exists():
        o = json.loads(p.read_text(encoding="utf-8"))
        got = {c: x[4] for c, x in (o.get("rows") or {}).items() if c in codes and x[4]}
        if o.get("days") and got:
            return {"date": o["days"][-1], "closes": got}
    return None


inp["base"] = {}
ref = datetime.date.fromisoformat(day) if day else today
for yrs in (1, 3, 5):
    try:
        t = ref.replace(year=ref.year - yrs)
    except ValueError:  # 2/29
        t = ref.replace(year=ref.year - yrs, day=28)
    b0 = closes_on(t)
    if b0:
        inp["base"][f"{yrs}y"] = b0
print("漲跌起點", {k: (v["date"], len(v["closes"])) for k, v in inp["base"].items()} or "本站資料還不夠（網頁改用月均價當起點）", flush=True)

# 加權報酬指數（含息）：OpenAPI 只有本月，和上次存的合併，留最近 90 天
old_live = load(ROOT / "live.json", {})
tr = {d: v for d, v in (old_live.get("tr") or {}).get("daily", [])}
for d, v in oa.total_return_month():
    tr[d] = v
inp["tr"] = sorted(tr.items())[-90:]

# 除權除息預告：網站行事曆用；另外累積全部股票的預告，除息當天算還原因子
notice = oa.exdiv_notice()
if notice:
    inp["exdiv"] = [x for x in notice if x["code"] in codes]
    NP = ROOT / "data" / "u" / "exdiv-notice.json"
    log = {(x["code"], x["date"]): x for x in load(NP, [])}
    for x in notice:
        log[(x["code"], x["date"])] = x
    keep = (today - datetime.timedelta(days=60)).isoformat()
    save(NP, sorted((x for x in log.values() if x["date"] >= keep), key=lambda x: (x["date"], x["code"])))
    print("除權息預告", len(notice), "筆，網站股票", len(inp["exdiv"]), flush=True)
    if day:
        EP = ROOT / "data" / "u" / "exdiv.json"
        ev = load(EP, {"source": "本站依證交所 OpenAPI 除權除息預告表（TWT48U_ALL）與前一交易日收盤自行計算：還原因子＝(前一日收盤 − 現金股利) ÷ (1 ＋ 配股率) ÷ 前一日收盤", "events": {}})
        prev_close = {}
        for c, bars in K["items"].items():
            p = [b for b in bars if b[0] < day]
            if p:
                prev_close[c] = p[-1][4]
        for p in sorted((ROOT / "data" / "u" / "m").glob("*.twse.json"))[-2:]:
            o = json.loads(p.read_text(encoding="utf-8"))
            for c, arr in (o.get("closes") or {}).items():
                vals = [(d, v) for d, v in zip(o["days"], arr) if v and d < day]
                if vals:
                    prev_close[c] = vals[-1][1]
        n = 0
        for x in log.values():
            if x["date"] != day:
                continue
            pc, cash, stk = prev_close.get(x["code"]), x.get("cash") or 0, x.get("stock") or 0
            if not pc or not (cash or stk) or cash >= pc:
                continue
            refp = (pc - cash) / (1 + (stk if stk < 1 else 0))
            e = {"date": day, "f": round(refp / pc, 6), "v": round(pc - refp, 6), "t": x.get("type") or None}
            lst = [y for y in ev["events"].get(x["code"], []) if y["date"] != day] + [e]
            ev["events"][x["code"]] = sorted(lst, key=lambda y: y["date"])
            n += 1
        ev["updated"] = datetime.datetime.now(tz).strftime("%Y-%m-%d %H:%M")
        save(EP, ev)
        print("今天除權息、算出還原因子", n, "檔", flush=True)

print("資料日期", inp["date"], "抓到", len(inp["rows"]), "/", len(codes), "缺", sorted(codes - set(inp["rows"])), flush=True)
p = pathlib.Path("/tmp/in.json"); p.write_text(json.dumps(inp, ensure_ascii=False), encoding="utf-8")
subprocess.run([sys.executable, str(ROOT / "tools" / "update_live.py"), "daily", str(p)], check=True)
