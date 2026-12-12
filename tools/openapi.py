"""證交所、櫃買中心的「開放資料 OpenAPI」（有開放授權，可以用程式取用）。

本站的排程只從這兩個網址抓資料，不再抓證交所、櫃買中心的一般網頁：
  證交所 https://openapi.twse.com.tw/v1/       （使用說明：https://openapi.twse.com.tw/）
  櫃買中心 https://www.tpex.org.tw/openapi/v1/  （使用說明：https://www.tpex.org.tw/openapi/）
OpenAPI 只提供「最新一個交易日」（或當月）的資料，不能指定過去的日期，所以歷史資料由本站每天自己累積。
"""
import json, time, urllib.request

TWSE = "https://openapi.twse.com.tw/v1/"
TPEX = "https://www.tpex.org.tw/openapi/v1/"
_last = [0.0]


def get(url, retries=4, gap=1.5):
    """回傳 JSON（通常是 list）；抓不到回 None。"""
    for i in range(retries):
        wait = gap - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "value-taiwan-stock (open data)", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.loads(r.read().decode("utf-8-sig", "replace"))
        except Exception as e:
            print(f"  retry {i + 1} {url}: {str(e)[:80]}", flush=True)
            time.sleep(10 * (i + 1))
    return None


def twse(path):
    j = get(TWSE + path)
    return j if isinstance(j, list) else []


def tpex(path):
    j = get(TPEX + path)
    return j if isinstance(j, list) else []


def num(x):
    if x is None:
        return None
    s = str(x).replace(",", "").strip()
    if s in ("", "-", "--", "---", "X0.00", "N/A"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def ad(s):
    """民國日期 1151211、115/12/11、115年12月11日 → 2026-12-11；西元 20261211 也可以。抓不懂回 None。"""
    s = str(s or "").strip().replace("年", "/").replace("月", "/").replace("日", "")
    try:
        if "/" in s:
            y, m, d = [int(x) for x in s.split("/")]
        elif len(s) == 8:
            y, m, d = int(s[:4]), int(s[4:6]), int(s[6:])
        elif len(s) == 7:
            y, m, d = int(s[:3]), int(s[3:5]), int(s[5:])
        else:
            return None
    except ValueError:
        return None
    if y < 1911:
        y += 1911
    return f"{y:04d}-{m:02d}-{d:02d}"


def ym(s):
    """民國年月 11410 → 2025-10"""
    s = str(s or "").strip()
    try:
        y, m = int(s[:-2]), int(s[-2:])
    except ValueError:
        return None
    return f"{y + 1911 if y < 1911 else y:04d}-{m:02d}"


def pick(r, *names):
    """欄位名稱有時會小改：依序找第一個存在的欄位"""
    for n in names:
        if n in r and r[n] not in (None, ""):
            return r[n]
    return None


def twse_quotes():
    """上市：最新交易日全部證券的收盤行情。回傳 (日期, {代號: dict})"""
    out, day = {}, None
    for r in twse("exchangeReport/STOCK_DAY_ALL"):
        c = str(r.get("Code", "")).strip()
        cl = num(r.get("ClosingPrice"))
        if not c or not cl:
            continue
        day = day or ad(r.get("Date"))
        out[c] = {"name": str(r.get("Name", "")).strip(), "open": num(r.get("OpeningPrice")), "high": num(r.get("HighestPrice")),
                  "low": num(r.get("LowestPrice")), "close": cl, "change": num(r.get("Change")),
                  "shares": num(r.get("TradeVolume")), "amount": num(r.get("TradeValue"))}
    return day, out


def twse_ratios():
    """上市：最新交易日的本益比、殖利率、淨值比。回傳 (日期, {代號: [本益比, 淨值比, 殖利率]})"""
    out, day = {}, None
    for r in twse("exchangeReport/BWIBBU_ALL"):
        c = str(r.get("Code", "")).strip()
        if not c:
            continue
        day = day or ad(r.get("Date"))
        pe = num(r.get("PEratio"))
        out[c] = [pe if pe and pe > 0 else None, num(r.get("PBratio")), num(r.get("DividendYield"))]
    return day, out


def tpex_quotes():
    """上櫃：最新交易日收盤行情。回傳 (日期, {代號: dict})"""
    out, day = {}, None
    for r in tpex("tpex_mainboard_daily_close_quotes"):
        c = str(r.get("SecuritiesCompanyCode", "")).strip()
        cl = num(r.get("Close"))
        if not c or not cl:
            continue
        day = day or ad(r.get("Date"))
        out[c] = {"name": str(r.get("CompanyName", "")).strip(), "open": num(r.get("Open")), "high": num(r.get("High")),
                  "low": num(r.get("Low")), "close": cl, "change": num(r.get("Change")),
                  "shares": num(r.get("TradingShares")), "amount": num(r.get("TransactionAmount"))}
    return day, out


def tpex_ratios():
    out, day = {}, None
    for r in tpex("tpex_mainboard_peratio_analysis"):
        c = str(r.get("SecuritiesCompanyCode", "")).strip()
        if not c:
            continue
        day = day or ad(r.get("Date"))
        pe = num(r.get("PriceEarningRatio"))
        out[c] = [pe if pe and pe > 0 else None, num(r.get("PriceBookRatio")), num(r.get("YieldRatio"))]
    return day, out


def taiex():
    """加權指數：最新交易日收盤與漲跌點數（MI_INDEX 大盤統計資訊）。回傳 (日期, {"close","change"}) 或 (None, None)"""
    for r in twse("exchangeReport/MI_INDEX"):
        if str(r.get("指數", "")).strip() == "發行量加權股價指數":
            sign = "-" if "-" in str(r.get("漲跌", "")) else ""
            pts = num(r.get("漲跌點數"))
            return ad(r.get("日期")), {"close": num(r.get("收盤指數")), "change": (-pts if sign and pts else pts)}
    return None, None


def taiex_month():
    """加權指數：本月每天的開高低收（MI_5MINS_HIST）。[{date, o, h, l, c}]"""
    out = []
    for r in twse("indicesReport/MI_5MINS_HIST"):
        d, c = ad(r.get("Date")), num(r.get("ClosingIndex"))
        if d and c:
            out.append({"date": d, "o": num(r.get("OpeningIndex")), "h": num(r.get("HighestIndex")), "l": num(r.get("LowestIndex")), "c": c})
    return sorted(out, key=lambda x: x["date"])


def total_return_month():
    """發行量加權股價報酬指數（含息）：本月每天的值（MFI94U）。[[date, value]]"""
    out = []
    for r in twse("indicesReport/MFI94U"):
        d = ad(r.get("Date"))
        v = num(pick(r, "TAIEXTotalReturnIndex", "TotalReturnIndex", "發行量加權股價報酬指數"))
        if d and v:
            out.append([d, v])
    return sorted(out)


def exdiv_notice():
    """上市股票除權除息預告表（TWT48U_ALL）"""
    out = []
    for r in twse("exchangeReport/TWT48U_ALL"):
        c, d = str(r.get("Code", "")).strip(), ad(r.get("Date"))
        if c and d:
            out.append({"code": c, "name": str(r.get("Name", "")).strip(), "date": d, "type": str(r.get("Exdividend", "")).strip(),
                        "cash": num(r.get("CashDividend")), "stock": num(r.get("StockDividendRatio"))})
    return out


def month_stats():
    """上市個股月成交資訊（FMSRFK_ALL）：最近一個完整月份的最高、最低、加權平均價。回傳 (年月, {代號: {high, low, avg}})"""
    out, m = {}, None
    for r in twse("exchangeReport/FMSRFK_ALL"):
        c = str(r.get("Code", "")).strip()
        h, l, a = num(r.get("HighestPrice")), num(r.get("LowestPrice")), num(r.get("WeightedAvgPriceAB"))
        if c and h and l and a:
            m = m or ym(r.get("Month"))
            out[c] = {"high": h, "low": l, "avg": a}
    return m, out
