#!/usr/bin/env python3
"""STAMPY 30-minute MM live feed - V8 (Python 3 standard library only).

Layer 1  Data Collector : DexScreener, BSC RPC (pool + whale wallets), Binance/CoinGecko (BNB/BTC/CAKE), GoPlus (holders).
Layer 2  MM Team Lead   : 30-minute deltas, 4-level circuit breaker, depth_matrix ($1k-$50k buy/sell),
                          mm_kpis (+-2% depth, fee APR, inventory, turnover), Plan A/B/C, P0/P1/P2 dev & ops tickets.
Every human-readable string is emitted in 3 languages: {"ko": ..., "vi": ..., "en": ...}.
V8 adds live_metrics: GeckoTerminal changes/trades/flow/volatility/holders + LP NFT owner + regime.
Output: data/live-feed.json  (public file - only public on-chain / market data).
"""
import json, math, os, sys, urllib.request, urllib.parse, datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "live-feed.json")
TZ = datetime.timezone(datetime.timedelta(hours=7))

PAIR = "0x288Dc52188e9aFe9A6842D98d1646F3d262ca323"
USDT = "0x55d398326f99059fF775485246999027B3197955"
STAMPY = "0x9e2A6BC92Da5a3b073C753C31a18e4fbAC09a471"
RPCS = ["https://bsc-dataseed.binance.org", "https://bsc-dataseed1.defibit.io",
        "https://bsc-dataseed1.ninicoin.io", "https://bsc-rpc.publicnode.com"]
FEE = 0.0025            # PancakeSwap V3 fee tier 0.25 % (tickSpacing 50)
LP_FEE_SHARE = 0.68     # share of the 0.25 % that goes to LPs (rest: CAKE burn / treasury)
TOTAL_SUPPLY = 10_000_000_000
SIZES = [1000, 5000, 10000, 25000, 50000]
BANDS = [  # key, lower, upper, value share
    ("band1", 0.0021, 0.0028, 0.45),
    ("band2", 0.0016, 0.0021, 0.35),
    ("band3", 0.0028, 0.0050, 0.20),
]
STAGES = [("A", 2800), ("B", 52800), ("C", 142800)]   # cumulative USDT deployed into the 3 bands


def L(ko, vi, en):
    return {"ko": ko, "vi": vi, "en": en}


WALLETS = [  # key, address, label, kind
    ("b89c", "0xb89cca524eed480d343eca8791fd3a8ed1957793",
     L("12/07 분할 매도 고래 (0xb89c…7793)", "Cá voi xả chia nhỏ ngày 07/12 (0xb89c…7793)", "12/07 split-dump whale (0xb89c…7793)"), "whale"),
    ("f648", "0xf648f8e889cd901b1d191289ca826e1a340c3c2d",
     L("12/10 매도 지갑 (0xf648…3c2d)", "Ví bán ngày 10/12 (0xf648…3c2d)", "12/10 seller wallet (0xf648…3c2d)"), "whale"),
    ("d167", "0xd167cf218a232f7d8d2bc7c98b19d7425f87c89f",
     L("봇 패턴 지갑 (0xd167…c89f)", "Ví có dấu hiệu bot (0xd167…c89f)", "Bot-pattern wallet (0xd167…c89f)"), "whale"),
    ("lp", "0x23759ffce353fd4014924b562e02ed9dd0c50aea",
     L("LP NFT #7817341 보유 지갑 (0x2375…0aea)", "Ví giữ LP NFT #7817341 (0x2375…0aea)", "LP NFT #7817341 holder (0x2375…0aea)"), "lp"),
    ("top1", "0x22a69d6db2c1115ab509ec5c750e1cb35e2eabca", L("상위1 · 커뮤니티 40%", "Top 1 · Cộng đồng 40%", "Top 1 · Community 40%"), "top6"),
    ("top2", "0xa72fa8f4f3cfd01c6ae00e7552ab3d46c7d4463b", L("상위2 · 생태계 20%", "Top 2 · Hệ sinh thái 20%", "Top 2 · Ecosystem 20%"), "top6"),
    ("top3", "0x74fee29a6f2404df108c99307612e3283eaa2e36", L("상위3 · 팀 15%", "Top 3 · Team 15%", "Top 3 · Team 15%"), "top6"),
    ("top4", "0xf9a7ebf24b0b4d0c906665774b518ac001efed2e", L("상위4 · 시드 10%", "Top 4 · Seed 10%", "Top 4 · Seed 10%"), "top6"),
    ("top5", "0x19efb86fc9f89ff9484279fddcdcae5b2a3629a9", L("상위5 · 유동성 9.5%", "Top 5 · Thanh khoản 9.5%", "Top 5 · Liquidity 9.5%"), "top6"),
    ("top6", "0xe63d6e9136cb0a07dcea2e94b4546d9165eb036f", L("상위6 · 전략 5%", "Top 6 · Dự trữ chiến lược 5%", "Top 6 · Strategic reserve 5%"), "top6"),
]
# 0xc172…ceab sold out on 12/07 (0 STAMPY). Its full address is not on file yet -> listed as a static note, not polled.
EXITED = [("c172", "0xc17261b6…7ceab",
           L("12/07 전량 매도 지갑 (0xc172…ceab)", "Ví đã bán hết ngày 07/12 (0xc172…ceab)", "12/07 full-exit wallet (0xc172…ceab)"))]
UA = {"User-Agent": "stampy-mm-feed/6.0", "Accept": "application/json", "Content-Type": "application/json"}


def http_json(url, body=None, timeout=15):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def now_local():
    return datetime.datetime.now(TZ)


# ------------------------------------------------------------ Layer 1: collectors
def collect_dex():
    d = http_json("https://api.dexscreener.com/latest/dex/pairs/bsc/" + PAIR)
    p = (d.get("pairs") or [d.get("pair")])[0]
    tx = p.get("txns", {})
    return {
        "price": float(p["priceUsd"]),
        "chg_m5": p.get("priceChange", {}).get("m5"),
        "chg_h1": p.get("priceChange", {}).get("h1"),
        "chg_h6": p.get("priceChange", {}).get("h6"),
        "chg_h24": p.get("priceChange", {}).get("h24"),
        "vol_h1": p.get("volume", {}).get("h1"),
        "vol_h6": p.get("volume", {}).get("h6"),
        "vol_h24": p.get("volume", {}).get("h24"),
        "buys_h6": tx.get("h6", {}).get("buys"), "sells_h6": tx.get("h6", {}).get("sells"),
        "buys_h24": tx.get("h24", {}).get("buys"), "sells_h24": tx.get("h24", {}).get("sells"),
        "liq_usd": p.get("liquidity", {}).get("usd"),
        "fdv": p.get("fdv"),
    }


def _bal_call(token, addr):
    return {"to": token, "data": "0x70a08231" + addr[2:].lower().rjust(64, "0")}


def rpc_batch(calls):
    """calls: list of (method, params). Batch first, sequential fallback, across RPC endpoints."""
    last = None
    for url in RPCS:
        try:
            body = [{"jsonrpc": "2.0", "id": i, "method": m, "params": p} for i, (m, p) in enumerate(calls)]
            res = http_json(url, body, timeout=20)
            if isinstance(res, list) and len(res) == len(calls):
                res.sort(key=lambda x: x["id"])
                if all("result" in x for x in res):
                    return [x["result"] for x in res]
            raise RuntimeError("batch not supported")
        except Exception as e:
            last = e
            try:
                out = []
                for m, p in calls:
                    out.append(http_json(url, {"jsonrpc": "2.0", "id": 1, "method": m, "params": p}, timeout=12)["result"])
                return out
            except Exception as e2:
                last = e2
                continue
    raise RuntimeError("all RPC endpoints failed: %s" % last)


def collect_chain():
    calls = [("eth_blockNumber", []),
             ("eth_call", [_bal_call(USDT, PAIR), "latest"]),
             ("eth_call", [_bal_call(STAMPY, PAIR), "latest"]),
             ("eth_call", [{"to": PAIR, "data": "0x3850c7bd"}, "latest"]),   # slot0()
             ("eth_call", [{"to": PAIR, "data": "0x1a686502"}, "latest"])]   # liquidity()
    for _, a, _, _ in WALLETS:
        calls.append(("eth_call", [_bal_call(STAMPY, a), "latest"]))
        calls.append(("eth_call", [_bal_call(USDT, a), "latest"]))
    r = rpc_batch(calls)
    sq = int(r[3][2:66], 16)
    tick_hex = r[3][66:130]
    tick = int(tick_hex, 16)
    if tick >= 2 ** 255:
        tick -= 2 ** 256
    price = 1 / ((sq / 2 ** 96) ** 2)  # token0 = USDT, token1 = STAMPY  ->  USDT per STAMPY
    out = {"block": int(r[0], 16), "pool_usdt": int(r[1], 16) / 1e18, "pool_stampy": int(r[2], 16) / 1e18,
           "price_onchain": price, "tick": tick, "liquidity_L": int(r[4], 16) / 1e18, "wallets": {}}
    for i, (k, a, label, kind) in enumerate(WALLETS):
        out["wallets"][k] = {"address": a, "label": label, "kind": kind,
                             "stampy": int(r[5 + 2 * i], 16) / 1e18, "usdt": int(r[6 + 2 * i], 16) / 1e18}
    return out


def collect_market():
    syms = ["BNBUSDT", "BTCUSDT", "CAKEUSDT"]
    q = "?symbols=" + urllib.parse.quote(json.dumps(syms, separators=(",", ":")))
    for base in ["https://api.binance.com", "https://data-api.binance.vision"]:
        try:
            rows = http_json(base + "/api/v3/ticker/24hr" + q)
            m = {x["symbol"]: x for x in rows}
            return {s[:-4]: {"price": float(m[s]["lastPrice"]), "chg24": float(m[s]["priceChangePercent"]),
                             "vol24_usd": float(m[s]["quoteVolume"])} for s in syms}, base
        except Exception:
            continue
    d = http_json("https://api.coingecko.com/api/v3/simple/price?ids=binancecoin,bitcoin,pancakeswap-token"
                  "&vs_currencies=usd&include_24hr_change=true&include_24hr_vol=true")
    mp = {"BNB": "binancecoin", "BTC": "bitcoin", "CAKE": "pancakeswap-token"}
    return {k: {"price": d[v]["usd"], "chg24": d[v].get("usd_24h_change") or 0.0,
                "vol24_usd": d[v].get("usd_24h_vol") or 0.0} for k, v in mp.items()}, "coingecko"


def collect_holders():
    d = http_json("https://api.gopluslabs.io/api/v1/token_security/56?contract_addresses=" + STAMPY.lower())
    r = (d.get("result") or {}).get(STAMPY.lower()) or {}
    lp_locked = None
    for h in r.get("lp_holders") or []:
        if h.get("is_locked") in (1, "1"):
            lp_locked = True
    return {"holders": int(r["holder_count"]) if r.get("holder_count") else None,
            "lp_locked": bool(lp_locked), "buy_tax": r.get("buy_tax"), "sell_tax": r.get("sell_tax")}


# ------------------------------------------------------------ V8: live_metrics (same numbers as the browser engine)
GT_BASE = "https://api.geckoterminal.com/api/v2/networks/bsc/"
NPM_ADDR = "0x46A15B0b27311cedF172AB29E4f4766fbE7F4364"
UNCX_V3 = "0xfe88dab083964c56429baa01f37ec2265abf1557"
LP_NFT = 7817341


def collect_live_metrics(chain):
    """GeckoTerminal pool/trades/ohlcv/token-info + LP NFT owner. Best effort; missing parts stay None."""
    lm = {"source": "geckoterminal+bsc-rpc", "errors": []}
    try:
        a = http_json(GT_BASE + "pools/" + PAIR)["data"]["attributes"]
        pc, tx = a.get("price_change_percentage") or {}, (a.get("transactions") or {}).get("h24") or {}
        lm.update({"chg": {k: float(pc[k]) if pc.get(k) is not None else None for k in ("m5", "m15", "m30", "h1", "h6", "h24")},
                   "vol_h24": float((a.get("volume_usd") or {}).get("h24") or 0),
                   "buys_h24": tx.get("buys"), "sells_h24": tx.get("sells"), "buyers_h24": tx.get("buyers"), "sellers_h24": tx.get("sellers")})
    except Exception as e:
        lm["errors"].append("gt-pool: %s" % e)
    try:
        tr = [x["attributes"] for x in http_json(GT_BASE + "pools/" + PAIR + "/trades")["data"]]
        bv = sum(float(x["volume_in_usd"]) for x in tr if x["kind"] == "buy")
        sells = [x for x in tr if x["kind"] != "buy"]
        sv = sum(float(x["volume_in_usd"]) for x in sells)
        big = max(sells, key=lambda x: float(x["volume_in_usd"])) if sells else None
        bk = sorted(datetime.datetime.fromisoformat(x["block_timestamp"].replace("Z", "+00:00")).timestamp()
                    for x in tr if x["kind"] == "buy" and 900 <= float(x["volume_in_usd"]) <= 1100)
        pat = max([sum(1 for y in bk if 0 <= y - t0 <= 3600) for t0 in bk] or [0])
        lm["flow"] = {"trades": len(tr), "buy_usd": round(bv, 2), "sell_usd": round(sv, 2), "net_usd": round(bv - sv, 2),
                      "largest_sell_usd": round(float(big["volume_in_usd"]), 2) if big else 0,
                      "largest_sell_from": big["tx_from_address"] if big else None,
                      "split_buy_pattern_1h": pat, "split_buy_pattern": pat >= 5}
    except Exception as e:
        lm["errors"].append("gt-trades: %s" % e)
    try:
        o = http_json(GT_BASE + "pools/" + PAIR + "/ohlcv/minute?aggregate=15&limit=96")["data"]["attributes"]["ohlcv_list"][::-1]
        r = [math.log(o[i][4] / o[i - 1][4]) for i in range(1, len(o)) if o[i][4] > 0 and o[i - 1][4] > 0]
        if len(r) > 8:
            mu = sum(r) / len(r)
            lm["volatility_daily_pct"] = round(math.sqrt(sum((x - mu) ** 2 for x in r) / (len(r) - 1)) * math.sqrt(96) * 100, 2)
    except Exception as e:
        lm["errors"].append("gt-ohlcv: %s" % e)
    try:
        h = http_json(GT_BASE + "tokens/" + STAMPY + "/info")["data"]["attributes"].get("holders") or {}
        lm["holders"] = h.get("count")
        t10 = (h.get("distribution_percentage") or {}).get("top_10")
        lm["top10_pct"] = float(t10) if t10 is not None else None
    except Exception as e:
        lm["errors"].append("gt-info: %s" % e)
    try:
        res = rpc_batch([("eth_call", [{"to": NPM_ADDR, "data": "0x6352211e" + hex(LP_NFT)[2:].rjust(64, "0")}, "latest"])])
        owner = "0x" + res[0][-40:]
        lm["lp_nft"] = {"id": LP_NFT, "owner": owner, "locked": owner.lower() == UNCX_V3}
    except Exception as e:
        lm["errors"].append("lp-owner: %s" % e)
    ch = lm.get("chg") or {}
    h1, h6, h24 = ch.get("h1"), ch.get("h6"), ch.get("h24")
    ms = (lm.get("flow") or {}).get("largest_sell_usd") or 0
    if (h1 is not None and h1 <= -10) or (h24 is not None and h24 <= -15):
        rg = "dump"
    elif ms >= 3000:
        rg = "whale"
    elif (h6 is not None and h6 >= 15) or (h24 is not None and h24 >= 15):
        rg = "spike"
    elif h24 is not None and h24 >= 5:
        rg = "up"
    else:
        rg = "flat"
    p = chain.get("price_onchain")
    lm["regime"] = rg
    lm["buyback_allowed"] = bool(p and p < 0.0027)
    lm["triggers"] = {k: round(p * m, 7) for k, m in (("spike", 1.20), ("up", 1.05), ("down", 0.95), ("dump", 0.85))} if p else None
    return lm


# ------------------------------------------------------------ pool math (x*y=k full range + V3 ranges)
def swap(positions, p, amt, side):
    """positions: [(L, Pa, Pb)] in USDT-per-STAMPY price space. sell = STAMPY in, buy = USDT in. Returns new price."""
    a, s = amt * (1 - FEE), math.sqrt(p)
    for _ in range(80):
        if a <= 1e-9:
            break
        P = s * s
        if side == "sell":
            Lq = sum(q[0] for q in positions if q[1] < P <= q[2])
            bs = [b for q in positions for b in (q[1], q[2]) if b < P * (1 - 1e-12)]
            nb = max(bs) if bs else 0
            if Lq <= 0:
                if nb <= 0:
                    break
                s = math.sqrt(nb) * (1 - 1e-13); continue
            need = Lq * (1 / math.sqrt(nb) - 1 / s) if nb > 0 else math.inf
            if a <= need:
                s = 1 / (1 / s + a / Lq); a = 0
            else:
                a -= need; s = math.sqrt(nb) * (1 - 1e-13)
        else:
            Lq = sum(q[0] for q in positions if q[1] <= P < q[2])
            bs = [b for q in positions for b in (q[1], q[2]) if b > P * (1 + 1e-12) and b != math.inf]
            nb = min(bs) if bs else math.inf
            if Lq <= 0:
                if nb == math.inf:
                    break
                s = math.sqrt(nb) * (1 + 1e-13); continue
            need = Lq * (math.sqrt(nb) - s) if nb != math.inf else math.inf
            if a <= need:
                s = s + a / Lq; a = 0
            else:
                a -= need; s = math.sqrt(nb) * (1 + 1e-13)
    return s * s


def amounts(Lq, a, b, P):
    """token amounts (USDT, STAMPY) held by a range position at price P."""
    sa = math.sqrt(a)
    sb = math.sqrt(b) if b != math.inf else math.inf
    s = min(max(math.sqrt(P), sa), sb)
    x = Lq * (s - sa)
    y = Lq * (1 / s - (0 if sb == math.inf else 1 / sb)) if s > 0 else 0
    return x, y


def pool_tokens(positions, P):
    x = y = 0.0
    for q in positions:
        dx, dy = amounts(q[0], q[1], q[2], P)
        x += dx; y += dy
    return x, y


def usdt_to_move(positions, p, target):
    pts = sorted(set([p, target] + [b for q in positions for b in (q[1], q[2]) if p < b < target]))
    tot = 0.0
    for i in range(len(pts) - 1):
        P = pts[i]
        Lq = sum(q[0] for q in positions if q[1] <= P < q[2])
        tot += Lq * (math.sqrt(pts[i + 1]) - math.sqrt(P))
    return tot / (1 - FEE)


def stampy_to_move(positions, p, target):
    pts = sorted(set([p, target] + [b for q in positions for b in (q[1], q[2]) if target < b < p]), reverse=True)
    tot = 0.0
    for i in range(len(pts) - 1):
        P = pts[i]
        Lq = sum(q[0] for q in positions if q[1] < P <= q[2])
        tot += Lq * (1 / math.sqrt(pts[i + 1]) - 1 / math.sqrt(P))
    return tot / (1 - FEE)


def full_range(chain):
    return [(math.sqrt(chain["pool_usdt"] * chain["pool_stampy"]), 0.0, math.inf)]


def band_positions(U, p):
    """Split cumulative USDT budget U across the 3 bands by position VALUE (45/35/20). Bands fully below price take
    USDT only, bands above take STAMPY only (from the liquidity-share wallet)."""
    s = math.sqrt(p)
    unit = []  # per-unit-L (usdt, stampy_value) at price p
    for _, a, b, w in BANDS:
        x, y = amounts(1.0, a, b, p)
        unit.append((x, y * p, w))
    usdt_frac = sum(w * (x / (x + yv)) for x, yv, w in unit if x + yv > 0)
    V = U / usdt_frac if usdt_frac > 0 else 0
    pos, detail = [], []
    for (key, a, b, w), (x, yv, _) in zip(BANDS, unit):
        Lq = (w * V) / (x + yv) if x + yv > 0 else 0
        ux, uy = amounts(Lq, a, b, p)
        pos.append((Lq, a, b))
        detail.append({"band": key, "lower": a, "upper": b, "share": w, "L": Lq,
                       "usdt": ux, "stampy": uy, "value_usd": ux + uy * p})
    return pos, detail, V


def depth_matrix(positions, p):
    rows = []
    x0, _ = pool_tokens(positions, p)
    for usd in SIZES:
        # BUY: spend `usd` USDT
        pb = swap(positions, p, usd, "buy")
        xb, yb = pool_tokens(positions, pb)
        _, y0 = pool_tokens(positions, p)
        got = y0 - yb
        avg_b = usd / got if got > 0 else None
        # SELL: sell STAMPY worth `usd` at mid
        qty = usd / p
        ps = swap(positions, p, qty, "sell")
        xs, _ = pool_tokens(positions, ps)
        recv = x0 - xs
        avg_s = recv / qty if qty > 0 else None
        rows.append({
            "size_usd": usd,
            "buy": {"avg_price": avg_b, "end_price": pb, "impact_pct": (pb / p - 1) * 100,
                    "slippage_bps": (avg_b / p - 1) * 1e4 if avg_b else None, "stampy_out": got,
                    "pool_usdt_after": xb},
            "sell": {"stampy_in": qty, "avg_price": avg_s, "end_price": ps, "impact_pct": (ps / p - 1) * 100,
                     "slippage_bps": (1 - avg_s / p) * 1e4 if avg_s else None, "usdt_out": recv,
                     "pool_usdt_after": xs},
        })
    return rows


def mm_kpis(chain, dex, positions, p):
    x, y = pool_tokens(positions, p)
    tvl = x + y * p
    up = usdt_to_move(positions, p, p * 1.02)
    dn = stampy_to_move(positions, p, p * 0.98) * p
    vol = dex.get("vol_h24") or 0.0
    fee24 = vol * FEE
    return {
        "depth_plus2_usd": up, "depth_minus2_usd": dn, "depth_2pct_total_usd": up + dn,
        "fee_24h_usd": fee24, "fee_24h_lp_usd": fee24 * LP_FEE_SHARE,
        "fee_apr_pct": (fee24 * 365 / tvl * 100) if tvl else None,
        "fee_apr_lp_pct": (fee24 * LP_FEE_SHARE * 365 / tvl * 100) if tvl else None,
        "inventory_usdt_pct": x / tvl * 100 if tvl else None,
        "inventory_stampy_pct": y * p / tvl * 100 if tvl else None,
        "turnover_pct": vol / tvl * 100 if tvl else None,
        "tvl_usd": tvl, "volume_24h_usd": vol,
        "method": "full-range x*y=k model from on-chain pool balances, fee 0.25% applied before price move",
    }


def stage_scenarios(chain, p):
    base = full_range(chain)
    out = []
    for name, U in [("now", 0)] + STAGES:
        pos = list(base)
        detail, V = [], 0
        if U:
            bp, detail, V = band_positions(U, p)
            pos += bp
        s10 = swap(pos, p, 10000 / p, "sell")
        s50 = swap(pos, p, 50000 / p, "sell")
        out.append({"stage": name, "usdt_budget": U, "position_value_usd": V, "bands": detail,
                    "sell10k_pct": (s10 / p - 1) * 100, "sell50k_pct": (s50 / p - 1) * 100,
                    "depth_plus2_usd": usdt_to_move(pos, p, p * 1.02),
                    "depth_minus2_usd": stampy_to_move(pos, p, p * 0.98) * p})
    return out


# ------------------------------------------------------------ Layer 2: MM team lead engine
LEVELS = {
    "green": L("그린 · 정상", "XANH · Bình thường", "GREEN · Normal"),
    "yellow": L("옐로 · 주의", "VÀNG · Chú ý", "YELLOW · Watch"),
    "orange": L("오렌지 · 경계", "CAM · Cảnh giác", "ORANGE · Alert"),
    "red": L("레드 · 비상", "ĐỎ · Khẩn cấp", "RED · Emergency"),
}
LEGACY_GRADE = {"좋음": "green", "보통": "green", "주의": "yellow", "경보": "red"}


def pct(a, b):
    return None if (a is None or b in (None, 0)) else (a / b - 1) * 100


def usd(v):
    return "$" + format(int(round(v)), ",") if v is not None else "—"


def sp(v, d=1):
    return ("%+." + str(d) + "f%%") % v if v is not None else "—"


def market_items(mk):
    items = []
    b = mk["BNB"]; c = b["chg24"]
    if c <= -3:
        s = L("BNB 24시간 %s — BSC 전체 매수 여력이 줄어드는 날입니다." % sp(c),
              "BNB 24h %s — sức mua toàn mạng BSC đang yếu đi." % sp(c),
              "BNB 24h %s — buying power across BSC is shrinking today." % sp(c))
        a = L("큰 바이백·유동성 추가는 6시간 미루고, 감시봇 알림 기준을 $500으로 낮춥니다.",
              "Hoãn buyback lớn và nạp thanh khoản 6 giờ; hạ ngưỡng cảnh báo bot giám sát xuống $500.",
              "Delay large buybacks / LP adds by 6h and drop the watcher alert threshold to $500.")
        imp = "high"
    elif c >= 3:
        s = L("BNB 24시간 %s — BSC로 신규 자금이 유입되는 구간입니다." % sp(c),
              "BNB 24h %s — dòng tiền mới đang chảy vào BSC." % sp(c),
              "BNB 24h %s — fresh capital is flowing into BSC." % sp(c))
        a = L("잠금 링크·DexScreener 프로필 등 '신뢰 간판'을 이 시간대에 집중 노출합니다. 추격 매수는 금지.",
              "Đẩy mạnh hiển thị 'bảng hiệu uy tín' (link khóa LP, hồ sơ DexScreener) trong khung giờ này. Không mua đuổi.",
              "Push trust signals (lock links, DexScreener profile) in this window. No chasing buys.")
        imp = "high"
    else:
        s = L("BNB 24시간 %s — STAMPY에 주는 외부 바람은 약합니다." % sp(c),
              "BNB 24h %s — tác động bên ngoài lên STAMPY là nhỏ." % sp(c),
              "BNB 24h %s — little external pressure on STAMPY." % sp(c))
        a = L("계획된 일정(잠금·감시·공지)대로 진행합니다.", "Tiếp tục theo lịch đã định (khóa LP · giám sát · thông báo).",
              "Stay on the planned schedule (lock · watch · announce).")
        imp = "medium"
    items.append({"key": "BNB", "name": L("BNB (BSC 기축 코인)", "BNB (đồng nền của BSC)", "BNB (BSC base asset)"),
                  "price": b["price"], "chg24": c, "impact": imp, "summary": s, "action": a})
    t = mk["BTC"]; c = t["chg24"]
    if c <= -3:
        s = L("BTC 24시간 %s — 시장 전체 리스크오프, 소형 알트부터 매도가 나옵니다." % sp(c),
              "BTC 24h %s — thị trường risk-off, altcoin vốn hóa nhỏ bị bán trước." % sp(c),
              "BTC 24h %s — market-wide risk-off; small caps get sold first." % sp(c))
        a = L("광고·KOL 집행을 24시간 보류하고, Band 2(매수벽) 잔량을 점검합니다.",
              "Tạm dừng quảng cáo/KOL 24 giờ, kiểm tra lượng USDT còn lại ở Band 2 (tường mua).",
              "Pause ads/KOL spend for 24h and check remaining USDT in Band 2 (bid wall).")
        imp = "medium"
    elif c >= 3:
        s = L("BTC 24시간 %s — 리스크온, 신규 유입이 쉬운 날입니다." % sp(c),
              "BTC 24h %s — risk-on, dễ thu hút người dùng mới." % sp(c),
              "BTC 24h %s — risk-on; easier to attract new users." % sp(c))
        a = L("커뮤니티 미션·공지 노출을 늘립니다. Band 3(상승 사다리) 매도 물량 소진 속도를 1시간 단위로 확인.",
              "Tăng hiển thị nhiệm vụ cộng đồng/thông báo. Theo dõi tốc độ tiêu thụ thang bán Band 3 theo từng giờ.",
              "Boost community missions/posts. Track Band 3 (upside ladder) fill speed hourly.")
        imp = "medium"
    else:
        s = L("BTC 24시간 %s — 시장 날씨는 무난합니다." % sp(c), "BTC 24h %s — thời tiết thị trường ổn định." % sp(c),
              "BTC 24h %s — market weather is calm." % sp(c))
        a = L("STAMPY 자체 일정이 더 중요합니다. 변경 없음.", "Lịch riêng của STAMPY quan trọng hơn. Không thay đổi.",
              "STAMPY's own schedule matters more. No change.")
        imp = "low"
    items.append({"key": "BTC", "name": L("BTC (시장 전체 분위기)", "BTC (tâm lý toàn thị trường)", "BTC (overall market mood)"),
                  "price": t["price"], "chg24": c, "impact": imp, "summary": s, "action": a})
    k = mk["CAKE"]; c = k["chg24"]
    if c <= -4:
        s = L("CAKE 24시간 %s — 팬케익스왑 거래 활기가 식고 있습니다." % sp(c),
              "CAKE 24h %s — hoạt động giao dịch trên PancakeSwap đang nguội." % sp(c),
              "CAKE 24h %s — PancakeSwap activity is cooling." % sp(c))
        a = L("홍보는 '신뢰(잠금·소각 증빙)' 중심으로, 부스트 광고는 보류.", "Truyền thông tập trung vào 'uy tín' (bằng chứng khóa/đốt), hoãn boost quảng cáo.",
              "Keep comms trust-first (lock/burn proofs); hold paid boosts.")
        imp = "medium"
    elif c >= 4:
        s = L("CAKE 24시간 %s — 팬케익스왑에 사람이 몰립니다." % sp(c), "CAKE 24h %s — PancakeSwap đang đông người dùng." % sp(c),
              "CAKE 24h %s — PancakeSwap is busy." % sp(c))
        a = L("DexScreener·DEXTools 노출 효과가 커지는 시점입니다. 1월 트렌딩 주간 일정 점검.",
              "Thời điểm hiển thị DexScreener/DEXTools hiệu quả nhất. Rà lại lịch tuần trending tháng 1.",
              "DexScreener/DEXTools exposure pays off most now. Re-check the January trending-week plan.")
        imp = "medium"
    else:
        s = L("CAKE 24시간 %s — 팬케익스왑 분위기는 평소와 같습니다." % sp(c), "CAKE 24h %s — PancakeSwap như thường lệ." % sp(c),
              "CAKE 24h %s — PancakeSwap mood is normal." % sp(c))
        a = L("변경 없음.", "Không thay đổi.", "No change.")
        imp = "low"
    items.append({"key": "CAKE", "name": L("CAKE (팬케익스왑 활기)", "CAKE (độ sôi động của PancakeSwap)", "CAKE (PancakeSwap activity)"),
                  "price": k["price"], "chg24": c, "impact": imp, "summary": s, "action": a})
    return items


def wallet_items(chain, prev_snapshot, price):
    out = []
    pw = (prev_snapshot or {}).get("wallets", {})
    for k, w in chain["wallets"].items():
        before = pw.get(k, {})
        ds = w["stampy"] - before.get("stampy", w["stampy"])
        du = w["usdt"] - before.get("usdt", w["usdt"])
        dusd = ds * price
        if w["kind"] == "top6":
            moved = abs(ds) >= 1
            impact = "high" if moved else "low"
            note = (L("상위 지갑에서 %s개가 움직였습니다. 목적지(거래소·새 지갑)를 15분 안에 확인하고 공지 여부를 결정합니다." % format(int(abs(ds)), ","),
                      "Ví top vừa chuyển %s token. Xác minh đích đến (sàn/ví mới) trong 15 phút và quyết định có thông báo hay không." % format(int(abs(ds)), ","),
                      "%s tokens moved from a top wallet. Verify the destination (CEX / new wallet) within 15 min and decide on disclosure." % format(int(abs(ds)), ","))
                    if moved else
                    L("30분간 움직임 없음. 베스팅 계약으로 옮기면 이 줄은 '안전'으로 바뀝니다.",
                      "Không có biến động trong 30 phút. Khi chuyển vào hợp đồng vesting, dòng này sẽ thành 'an toàn'.",
                      "No movement in 30 min. Once moved into vesting, this line turns 'safe'."))
        elif w["kind"] == "lp":
            impact = "high"
            note = L("이 지갑 하나가 풀 전체(LP NFT #7817341)를 보유. UNCX 2년 잠금 전까지 외부 매수자가 가장 두려워하는 지점입니다.",
                     "Một ví duy nhất đang giữ toàn bộ pool (LP NFT #7817341). Trước khi khóa UNCX 2 năm, đây là điểm khiến người mua bên ngoài lo ngại nhất.",
                     "One wallet holds the entire pool (LP NFT #7817341). Until the 2-year UNCX lock, this is the #1 fear point for outside buyers.")
        else:
            impact = "high" if abs(dusd) >= 1000 or abs(ds) >= 1_000_000 or abs(du) >= 1000 else ("medium" if abs(dusd) >= 200 else "low")
            if dusd <= -200:
                note = L("30분 동안 STAMPY 약 %s어치 감소(매도 추정). 감시봇 경보 → 사실 확인 → 필요 시 공지." % usd(-dusd),
                         "Giảm khoảng %s STAMPY trong 30 phút (nghi bán ra). Bot cảnh báo → xác minh → thông báo nếu cần." % usd(-dusd),
                         "Down ~%s of STAMPY in 30 min (likely sell). Watcher alert → verify → disclose if needed." % usd(-dusd))
            elif dusd >= 200:
                note = L("30분 동안 STAMPY 약 %s어치 증가(재매수 추정). 추격 매수 없이 계획대로." % usd(dusd),
                         "Tăng khoảng %s STAMPY trong 30 phút (nghi mua lại). Không mua đuổi, giữ kế hoạch." % usd(dusd),
                         "Up ~%s of STAMPY in 30 min (likely re-buy). No chasing; stick to plan." % usd(dusd))
            elif w["usdt"] >= 1000:
                note = L("USDT %s 대기 중 — 언제든 재매수·재매도 가능한 1순위 감시 대상." % usd(w["usdt"]),
                         "Đang chờ %s USDT — có thể mua/bán lại bất cứ lúc nào, ưu tiên giám sát số 1." % usd(w["usdt"]),
                         "%s USDT parked — can re-enter or dump any time; priority-1 watch." % usd(w["usdt"]))
            else:
                note = L("30분간 큰 움직임 없음. 계속 감시.", "Không có biến động lớn trong 30 phút. Tiếp tục theo dõi.",
                         "No significant movement in 30 min. Keep watching.")
        out.append({"key": k, "label": w["label"], "address": w["address"], "kind": w["kind"],
                    "stampy": w["stampy"], "usdt": w["usdt"], "d_stampy": ds, "d_usdt": du,
                    "d_usd": dusd, "impact": impact, "note": note})
    for k, a, label in EXITED:
        out.append({"key": k, "label": label, "address": a, "kind": "exited", "stampy": 0, "usdt": None,
                    "d_stampy": 0, "d_usdt": 0, "d_usd": 0, "impact": "low",
                    "note": L("12/07 약 $887 매도 후 STAMPY 잔고 0 (전량 정리). 전체 주소 확정 후 실시간 추적에 추가합니다.",
                              "Đã bán khoảng $887 ngày 07/12, số dư STAMPY = 0 (thoát hết). Sẽ thêm vào theo dõi realtime khi xác nhận đủ địa chỉ.",
                              "Sold ~$887 on 12/07, STAMPY balance 0 (fully exited). Will be added to live tracking once the full address is confirmed.")})
    return out


OWNERS = {
    "sc": L("스마트컨트랙트팀", "Team Smart Contract", "Smart-contract team"),
    "be": L("백엔드·봇팀", "Team Backend & Bot", "Backend & bot team"),
    "wa": L("패밀리월렛 앱팀", "Team ví FamilyWallet", "FamilyWallet app team"),
    "mm": L("MM팀장", "Trưởng nhóm MM", "MM lead"),
    "ceo": L("대표님 (서명)", "CEO (ký duyệt)", "CEO (signer)"),
    "cm": L("커뮤니티팀", "Team cộng đồng", "Community team"),
    "mk": L("마케팅팀", "Team marketing", "Marketing team"),
    "fi": L("재무팀", "Team tài chính", "Finance team"),
    "lg": L("법무·컴플라이언스", "Pháp chế & tuân thủ", "Legal & compliance"),
}
NPM = "PancakeSwap V3 NonfungiblePositionManager 0x46A15B0b27311cedF172AB29E4f4766fbE7F4364"
UNCX = "UNCX V3 Locker 0xfe88DAB083964C56429baa01F37eC2265AbF1557"
MEVRPC = "MEV RPC: bscrpc.pancakeswap.finance / rpc.48.club"


def T(i, pri, owner, tool, due, title, dod):
    return {"id": i, "priority": pri, "owner": owner, "tool": tool, "due": due, "title": title, "dod": dod}


PHASES = [  # start date, phase name, dev tickets, ops tickets
    ("2026-12-01", L("1단계 · 잠금·감시 준비 (12/14~12/15)", "Giai đoạn 1 · Khóa LP & giám sát (14–15/12)", "Phase 1 · Lock & watch (Dec 14–15)"),
     [T("DEV-101", "P0", "be", "Bot server config · BscScan", "2026-12-14 09:00",
        L("기존 $3,500 봇을 '감시 전용'으로 전환 — 자전(왕복) 주문 0건", "Chuyển bot $3,500 hiện tại sang chế độ 'chỉ giám sát' — 0 lệnh mua-bán vòng (wash)", "Switch the existing $3,500 bot to watch-only — zero round-trip (wash) orders"),
        L("봇 지갑 24시간 스왑 0건 · 봇 지갑 주소가 감시 목록에 등록됨", "Ví bot 0 swap trong 24h · địa chỉ ví bot đã có trong danh sách giám sát", "0 swaps from bot wallets for 24h · bot addresses registered in the watch list")),
      T("DEV-102", "P0", "be", "BSC RPC eth_getLogs/WSS · Telegram Bot API", "2026-12-14 12:00",
        L("고래 감시봇 가동: 풀 0x288D… Swap/Mint/Burn + STAMPY Transfer 구독, $1,000↑ 매도·30분 −5%·LP 변동·상위 6지갑 이동 알림",
          "Chạy bot giám sát cá voi: subscribe Swap/Mint/Burn của pool 0x288D… + Transfer STAMPY; cảnh báo bán ≥$1,000, −5%/30 phút, biến động LP, ví top 6 di chuyển",
          "Launch whale watcher: subscribe pool 0x288D… Swap/Mint/Burn + STAMPY Transfer; alert on ≥$1,000 sells, −5%/30 min, LP changes, top-6 moves"),
        L("테스트 알림 5종 수신 · 블록 확정 후 p95 30초 이내 도착 · 알림 JSON 스펙 준수", "Nhận đủ 5 loại cảnh báo test · p95 < 30 giây sau khi block xác nhận · đúng spec JSON", "5 test alert types received · p95 < 30 s after block · payload matches JSON spec")),
      T("DEV-103", "P0", "ceo", "Safe{Wallet} app.safe.global (BSC)", "2026-12-14 18:00",
        L("Gnosis Safe 3/5 멀티시그 생성 (대표님·톤코퍼레이션·원컴퍼니재단 2명·외부 1명)", "Tạo multisig Gnosis Safe 3/5 (CEO · Ton Corporation · 2 người One Company Foundation · 1 bên ngoài)", "Create Gnosis Safe 3/5 multisig (CEO · Ton Corporation · 2 × One Company Foundation · 1 external)"),
        L("Safe 주소 공유 · 5명 서명자 확인 · 0 BNB 테스트 트랜잭션 3/5 서명 실행", "Chia sẻ địa chỉ Safe · xác minh 5 người ký · chạy giao dịch test 0 BNB với 3/5 chữ ký", "Safe address shared · 5 signers verified · 0-BNB test tx executed with 3/5 signatures")),
      T("DEV-104", "P0", "sc", UNCX, "2026-12-15 11:00",
        L("LP NFT #7817341을 UNCX V3 락커에 2년 잠금 (만료 2028-12-15, 0.25 BNB)", "Khóa LP NFT #7817341 vào UNCX V3 Locker 2 năm (hết hạn 15/12/2028, phí 0.25 BNB)", "Lock LP NFT #7817341 in the UNCX V3 locker for 2 years (unlock 2028-12-15, 0.25 BNB)"),
        L("잠금 tx 링크 공개 · GoPlus lp_holders.is_locked = 1 · 수수료 수령 권한은 Safe로", "Công khai link tx khóa · GoPlus lp_holders.is_locked = 1 · quyền nhận phí chuyển về Safe", "Lock tx link published · GoPlus lp_holders.is_locked = 1 · fee-collect rights point to the Safe")),
      T("DEV-105", "P1", "sc", NPM + " · " + MEVRPC, "2026-12-15 15:00",
        L("A단계 3단 밴드 배치: USDT $2,800 + STAMPY 66.8만 개 → Band1 $0.0021–0.0028 / Band2 $0.0016–0.0021 / Band3 $0.0028–0.0050",
          "Triển khai 3 band giai đoạn A: $2,800 USDT + 668k STAMPY → Band1 $0.0021–0.0028 / Band2 $0.0016–0.0021 / Band3 $0.0028–0.0050",
          "Deploy Stage A 3-band: $2,800 USDT + 668k STAMPY → Band1 $0.0021–0.0028 / Band2 $0.0016–0.0021 / Band3 $0.0028–0.0050"),
        L("포지션 NFT 3개 Safe 소유 · tick이 tickSpacing 50 배수 · 체결 미끄러짐 ≤ 1%", "3 NFT vị thế thuộc Safe · tick là bội số của tickSpacing 50 · trượt giá khi khớp ≤ 1%", "3 position NFTs owned by the Safe · ticks are multiples of tickSpacing 50 · execution slippage ≤ 1%")),
      T("DEV-106", "P1", "be", MEVRPC, "2026-12-15 18:00",
        L("재무·봇 서명 지갑의 RPC를 전부 MEV 차단 통로로 변경, 미끄러짐 상한 1%(최대 2%)", "Đổi RPC của mọi ví ký (treasury/bot) sang kênh chống MEV, giới hạn trượt giá 1% (tối đa 2%)", "Point every treasury/bot signer to an MEV-protected RPC; slippage cap 1% (hard max 2%)"),
        L("eth_call to 0x…48 → 0x30 응답(48Club) 또는 PancakeSwap MEV Guard 활성 확인 · 설정 스크린샷 공유", "eth_call tới 0x…48 trả về 0x30 (48Club) hoặc xác nhận PancakeSwap MEV Guard đã bật · gửi ảnh cấu hình", "eth_call to 0x…48 returns 0x30 (48Club) or PancakeSwap MEV Guard confirmed · config screenshot shared"))],
     [T("OPS-101", "P0", "cm", "Telegram · X · Website", "2026-12-15 20:00",
        L("통합 공지(KO/VI/EN): LP 2년 잠금 링크 + 상위 6지갑 주소·용도 + 베스팅 일정 + 12/16~18 공개 바이백 $1만",
          "Thông báo tổng hợp (KO/VI/EN): link khóa LP 2 năm + địa chỉ & mục đích 6 ví top + lịch vesting + buyback công khai $10k ngày 16–18/12",
          "Unified announcement (KO/VI/EN): 2-year LP lock link + top-6 wallet addresses & purposes + vesting schedule + public $10k buyback Dec 16–18"),
        L("3채널 동시 게시 · 가격 약속·'같이 사자'·수익 보장 문구 0개 · 법무 확인 완료", "Đăng đồng thời 3 kênh · 0 câu hứa giá / rủ mua / cam kết lợi nhuận · pháp chế đã duyệt", "Posted on 3 channels at once · 0 price promises / 'let's buy together' / profit guarantees · legal sign-off")),
      T("OPS-102", "P0", "cm", "Telegram pin · X pin · Website header", "2026-12-14 18:00",
        L("공식 컨트랙트 0x9e2A6BC92Da5a3b073C753C31a18e4fbAC09a471 상단 고정 + '이 주소 외 전부 가짜' 안내", "Ghim hợp đồng chính thức 0x9e2A6BC92Da5a3b073C753C31a18e4fbAC09a471 + cảnh báo 'mọi địa chỉ khác đều là giả'", "Pin the official contract 0x9e2A6BC92Da5a3b073C753C31a18e4fbAC09a471 + 'any other address is fake' notice"),
        L("TG·X·웹·Discord 4곳 고정 캡처 공유", "Gửi ảnh chụp đã ghim ở 4 nơi: TG · X · web · Discord", "Pinned screenshots from TG · X · web · Discord")),
      T("OPS-103", "P1", "mk", "DexScreener Enhanced Info · DEXTools", "2026-12-18 18:00",
        L("DexScreener($299)·DEXTools($195) 등록 키트 준비: 로고 512px, 소개 3개 국어, 소셜, 잠금 링크", "Chuẩn bị bộ hồ sơ DexScreener ($299) & DEXTools ($195): logo 512px, mô tả 3 ngôn ngữ, mạng xã hội, link khóa", "Prepare DexScreener ($299) & DEXTools ($195) kit: 512px logo, 3-language description, socials, lock links"),
        L("키트 폴더 공유 · 결제 직전 가격표 재확인", "Chia sẻ thư mục hồ sơ · kiểm tra lại bảng giá ngay trước khi thanh toán", "Kit folder shared · price list re-checked right before payment")),
      T("OPS-104", "P1", "lg", "Reward policy doc", "2026-12-16 12:00",
        L("회원 보상 즉시 매도 가능 지급 중단 → 90일 선형 베스팅 전환 안내문", "Ngừng trả thưởng có thể bán ngay → chuyển sang vesting tuyến tính 90 ngày, soạn thông báo", "Stop instantly-sellable rewards → move to 90-day linear vesting; draft the notice"),
        L("안내문 3개 국어 확정 · 신규 보상 중 즉시 매도 가능 비중 0%", "Thông báo 3 ngôn ngữ đã chốt · tỷ lệ thưởng bán được ngay = 0%", "Notice final in 3 languages · instantly-sellable share of new rewards = 0%")),
      T("OPS-105", "P2", "cm", "Moderator macro", "2026-12-15 12:00",
        L("루머 대응 매크로: '잠금·소각 링크로 확인하세요' 한 줄 + 링크, 논쟁 금지", "Macro trả lời tin đồn: 'Vui lòng kiểm tra qua link khóa/đốt' + link, không tranh cãi", "Rumor macro: 'Verify via the lock/burn links' + links, no arguing"),
        L("모더레이터 전원 매크로 등록", "Toàn bộ moderator đã cài macro", "All moderators have the macro installed"))]),
    ("2026-12-16", L("2단계 · 공개 바이백 1차 (12/16~12/18)", "Giai đoạn 2 · Buyback công khai đợt 1 (16–18/12)", "Phase 2 · Public buyback #1 (Dec 16–18)"),
     [T("DEV-201", "P0", "sc", "UNCX Token Vesting · Safe 3/5", "2026-12-16 10:00",
        L("팀 15억·시드 10억·전략 5억 STAMPY를 베스팅 계약으로 이전 (팀 1년 절벽+36개월, 시드·전략 1년 잠금+10개월)", "Chuyển 1.5 tỷ (team) · 1 tỷ (seed) · 0.5 tỷ (chiến lược) STAMPY vào hợp đồng vesting (team: cliff 1 năm + 36 tháng; seed/chiến lược: khóa 1 năm + 10 tháng)", "Move team 1.5B · seed 1.0B · strategic 0.5B STAMPY into vesting (team: 1-yr cliff + 36 mo; seed/strategic: 1-yr lock + 10 mo)"),
        L("30억 개 잠금 확인 링크 3개 공개 · 지갑 잔고 0 확인", "Công khai 3 link xác nhận khóa 3 tỷ token · số dư ví gốc = 0", "3 lock-proof links for 3B tokens published · source wallets at 0")),
      T("DEV-202", "P0", "be", "SmartRouter 0x13f4EA83D0bd40E75C8222255bc855a974568Dd4 · QuoterV2 · " + MEVRPC, "2026-12-16 10:00",
        L("TWAP 바이백 봇: $10,000 / 72시간 = 72조각(평균 $139 ±20%), 30~90분 무작위, minOut=QuoterV2×0.99, deadline 120초", "Bot buyback TWAP: $10,000 / 72 giờ = 72 lệnh (trung bình $139 ±20%), ngẫu nhiên 30–90 phút, minOut = QuoterV2 × 0.99, deadline 120 giây", "TWAP buyback bot: $10,000 / 72h = 72 slices (avg $139 ±20%), random 30–90 min, minOut = QuoterV2 × 0.99, deadline 120 s"),
        L("72조각 전부 MEV 보호 체결 · 평균 미끄러짐 < 50bps · 24h +10% 상승 시 자동 일시정지 동작 확인", "72 lệnh đều khớp qua kênh chống MEV · trượt giá TB < 50 bps · tự tạm dừng khi giá +10%/24h", "All 72 slices filled via MEV protection · avg slippage < 50 bps · auto-pause on +10%/24h verified")),
      T("DEV-203", "P0", "sc", "0x000000000000000000000000000000000000dEaD", "2026-12-18 21:00",
        L("매입분 즉시 dEaD 주소 소각 + 소각 원장(JSON/CSV: 시각·tx·수량·평균가) 자동 생성", "Đốt ngay lượng mua về vào địa chỉ dEaD + tự tạo sổ đốt (JSON/CSV: thời gian · tx · số lượng · giá TB)", "Burn every fill to dEaD immediately + auto-generate a burn ledger (JSON/CSV: time · tx · qty · avg price)"),
        L("원장 합계 = 온체인 dEaD 증가량 (오차 0)", "Tổng sổ đốt = lượng tăng on-chain tại dEaD (sai số 0)", "Ledger total = on-chain dEaD balance increase (0 diff)")),
      T("DEV-204", "P1", "be", "Hot wallet policy", "2026-12-16 18:00",
        L("봇 지갑에는 하루치($3,400)만 충전, 개인키는 HSM/사람 보관, 감시봇은 키 없이 운영", "Ví bot chỉ nạp đủ 1 ngày ($3,400), private key giữ bằng HSM/người, bot giám sát chạy không cần key", "Bot hot wallet funded with 1 day only ($3,400); keys in HSM/human custody; watcher runs keyless"),
        L("잔고 상한 알림 설정 · 키 접근 로그", "Đặt cảnh báo trần số dư · log truy cập key", "Balance-cap alert set · key-access log on"))],
     [T("OPS-201", "P0", "cm", "Telegram · X", "2026-12-16~18 21:00",
        L("매일 21:00 바이백 결과 공지(매입량·평균가·소각 tx 링크)", "Mỗi ngày 21:00 công bố kết quả buyback (số lượng · giá TB · link tx đốt)", "Daily 21:00 buyback report (qty · avg price · burn tx links)"),
        L("3일 연속 · 숫자 오류 0 · 3개 국어", "3 ngày liên tiếp · 0 lỗi số liệu · 3 ngôn ngữ", "3 days in a row · 0 number errors · 3 languages")),
      T("OPS-202", "P1", "mk", "DexScreener · DEXTools · CoinGecko · CMC", "2026-12-18 18:00",
        L("4개 정보 사이트 신청 접수", "Nộp hồ sơ lên 4 trang thông tin", "Submit applications to 4 info sites"),
        L("접수 확인 메일 4건", "4 email xác nhận đã nhận hồ sơ", "4 confirmation emails")),
      T("OPS-203", "P1", "fi", "Finance ledger", "2026-12-18 18:00",
        L("바이백 $10,000 회계 처리 + '도장 소각분 선집행' 근거 문서화", "Hạch toán buyback $10,000 + lập hồ sơ cơ sở 'đốt trước phần doanh thu tem'", "Book the $10,000 buyback + document it as 'stamp-burn pre-execution'"),
        L("재무 원장·온체인 일치", "Sổ tài chính khớp on-chain", "Ledger reconciles with on-chain"))]),
    ("2026-12-21", L("3단계 · 1차 유동성·간판 (12/21~12/31)", "Giai đoạn 3 · Thanh khoản đợt 1 & bảng hiệu (21–31/12)", "Phase 3 · Liquidity #1 & listings (Dec 21–31)"),
     [T("DEV-301", "P0", "sc", NPM + " · Safe 3/5 · " + MEVRPC, "2026-12-28 10:00",
        L("B단계 +$50,000 3단 밴드 배치 (누적 $52,800: Band1 USDT $23,267 / Band2 $29,533 / Band3 STAMPY 673만 개)", "Giai đoạn B +$50,000 vào 3 band (lũy kế $52,800: Band1 $23,267 USDT / Band2 $29,533 / Band3 6.73 triệu STAMPY)", "Stage B +$50,000 into 3 bands (cumulative $52,800: Band1 $23,267 USDT / Band2 $29,533 / Band3 6.73M STAMPY)"),
        L("$1만 매도 충격 −15.7% → −5.0% 이하 · ±2% 깊이 $7.7k 이상 · NFT Safe 소유", "Tác động bán $10k từ −15.7% → ≤ −5.0% · độ sâu ±2% ≥ $7.7k · NFT thuộc Safe", "$10k sell impact −15.7% → ≤ −5.0% · ±2% depth ≥ $7.7k · NFTs owned by the Safe")),
      T("DEV-302", "P0", "be", "Rebalance bot · Safe Transaction Service API", "2026-12-28 15:00",
        L("리밸런싱 봇(제안 모드): Band1 경계 ±12% 이탈 또는 인벤토리 70:30 초과 시 Safe 트랜잭션 '제안'만 생성", "Bot tái cân bằng (chế độ đề xuất): khi giá lệch ±12% khỏi biên Band1 hoặc tồn kho vượt 70:30 → chỉ tạo 'đề xuất' giao dịch Safe", "Rebalance bot (propose-only): when price leaves Band1 edge by ±12% or inventory exceeds 70:30 → create a Safe tx proposal only"),
        L("테스트 제안 1건 생성 → 3/5 서명 → 실행 로그 공개", "Tạo 1 đề xuất test → 3/5 ký → công khai log thực thi", "1 test proposal → 3/5 signed → execution log published")),
      T("DEV-303", "P1", "sc", "BscScan token update · Trust Wallet assets PR", "2026-12-22 18:00",
        L("BscScan 토큰 정보 갱신 + Trust Wallet 로고 PR 제출", "Cập nhật thông tin token trên BscScan + gửi PR logo Trust Wallet", "Update BscScan token info + submit Trust Wallet logo PR"),
        L("BscScan 반영 · PR 번호 공유", "BscScan đã cập nhật · gửi số PR", "BscScan updated · PR number shared")),
      T("DEV-304", "P1", "wa", "FamilyWallet testnet", "2026-12-30 18:00",
        L("패밀리월렛 도장 결제에 STAMPY 결제 흐름 테스트넷 완료", "Hoàn tất luồng thanh toán tem bằng STAMPY trên testnet FamilyWallet", "Finish the STAMPY stamp-payment flow on FamilyWallet testnet"),
        L("E2E 테스트 20건 통과", "20 test E2E đạt", "20 E2E tests passing"))],
     [T("OPS-301", "P0", "mk", "DexScreener · DEXTools", "2026-12-24 18:00",
        L("DexScreener·DEXTools 프로필 노출 확인", "Xác nhận hồ sơ DexScreener · DEXTools đã hiển thị", "Confirm DexScreener · DEXTools profiles are live"),
        L("두 사이트 로고·소셜 표시 캡처", "Ảnh chụp logo & mạng xã hội trên 2 trang", "Screenshots of logo & socials on both")),
      T("OPS-302", "P1", "fi", "Transparency report", "2026-12-31 20:00",
        L("12/31 연말 투명성 보고서: 잠금·베스팅·소각·풀 깊이 1장 요약", "Báo cáo minh bạch cuối năm 31/12: khóa · vesting · đốt · độ sâu pool trong 1 trang", "Dec 31 year-end transparency report: locks · vesting · burns · pool depth on one page"),
        L("웹·TG 게시 · 3개 국어", "Đăng web & TG · 3 ngôn ngữ", "Posted on web & TG · 3 languages")),
      T("OPS-303", "P1", "mm", "PancakeSwap farm application", "2026-12-23 18:00",
        L("팬케익스왑 팜 신청서 제출", "Nộp đơn farm PancakeSwap", "Submit the PancakeSwap farm application"),
        L("접수 확인", "Đã xác nhận tiếp nhận", "Receipt confirmed")),
      T("OPS-304", "P2", "lg", "KOL contract template", "2026-12-31 18:00",
        L("1월 KOL 3~5명 후보 + '광고' 표시·가격 약속 금지 조항 계약서", "Danh sách 3–5 KOL tháng 1 + hợp đồng có điều khoản ghi rõ 'quảng cáo' & cấm hứa giá", "Shortlist 3–5 January KOLs + contract with 'ad' disclosure & no-price-promise clauses"),
        L("후보 명단·계약서 초안 공유", "Gửi danh sách & bản nháp hợp đồng", "Shortlist & draft contract shared"))]),
    ("2027-01-01", L("4단계 · 알리기 (2027-01)", "Giai đoạn 4 · Tăng nhận diện (01/2027)", "Phase 4 · Awareness (Jan 2027)"),
     [T("DEV-401", "P0", "sc", "Staking contract · 90-day linear vesting", "2027-01-15 10:00",
        L("스테이킹 보상 계약: 보상 90일 선형 해제 + 다계정 필터", "Hợp đồng staking: thưởng mở khóa tuyến tính 90 ngày + lọc đa tài khoản", "Staking rewards contract: 90-day linear release + sybil filter"),
        L("감사 체크리스트 통과 · 스테이킹 500만 개+", "Đạt checklist audit · staking ≥ 5 triệu token", "Audit checklist passed · ≥ 5M staked")),
      T("DEV-402", "P0", "sc", NPM + " · Safe 3/5 · " + MEVRPC, "2027-01-20 10:00",
        L("C단계 +$90,000 3단 밴드 배치 (누적 $142,800) — 그날 가격으로 밴드 재계산", "Giai đoạn C +$90,000 vào 3 band (lũy kế $142,800) — tính lại band theo giá ngày đó", "Stage C +$90,000 into 3 bands (cumulative $142,800) — recompute bands at that day's price"),
        L("$1만 매도 충격 ≤ −2.5% · ±2% 깊이 $17k+ · 풀 USDT $25만+", "Tác động bán $10k ≤ −2.5% · độ sâu ±2% ≥ $17k · USDT trong pool ≥ $250k", "$10k sell impact ≤ −2.5% · ±2% depth ≥ $17k · pool USDT ≥ $250k")),
      T("DEV-403", "P1", "wa", "TonTV · SceneDeal payment API", "2027-01-31 18:00",
        L("TonTV·SceneDeal STAMPY 결제 10% 할인 API 준비", "Chuẩn bị API giảm 10% khi thanh toán STAMPY cho TonTV · SceneDeal", "Ship the 10%-off STAMPY payment API for TonTV · SceneDeal"),
        L("스테이징 결제 100건 성공", "100 giao dịch staging thành công", "100 successful staging payments"))],
     [T("OPS-401", "P0", "cm", "Galxe · Zealy · TaskOn", "2027-01-08 10:00",
        L("미션 이벤트 오픈(무료 참여 가능, 다계정 필터, 보상 30일 잠금)", "Mở sự kiện nhiệm vụ (tham gia miễn phí, lọc đa tài khoản, thưởng khóa 30 ngày)", "Open mission campaign (free to join, sybil filter, rewards locked 30 days)"),
        L("필터 후 참여 지갑 1,000개", "1,000 ví hợp lệ sau lọc", "1,000 wallets after filtering")),
      T("OPS-402", "P0", "mk", "DexScreener Boost · DEXTools Ads · KOL", "2027-01-11~17",
        L("트렌딩 주간: 부스트 + 광고 + KOL 3~5명을 한 주에 집중 ($4,500)", "Tuần trending: boost + quảng cáo + 3–5 KOL dồn trong 1 tuần ($4,500)", "Trending week: boost + ads + 3–5 KOLs in one week ($4,500)"),
        L("신규 홀더 +500 · 일 실거래자 30명+", "+500 holder mới · ≥ 30 người giao dịch thật/ngày", "+500 new holders · ≥ 30 real traders/day")),
      T("OPS-403", "P1", "lg", "Ad policy", "2027-01-10 18:00",
        L("광고는 잠금·베스팅·정보등록 3개 링크 공개 후에만 집행", "Chỉ chạy quảng cáo sau khi đã công khai đủ 3 link: khóa · vesting · hồ sơ token", "Ads only after all 3 links (lock · vesting · token info) are public"),
        L("집행 전 체크리스트 서명", "Ký checklist trước khi chi", "Pre-spend checklist signed"))]),
    ("2027-02-01", L("5단계 · 실사용·거래소 (2027-02~05)", "Giai đoạn 5 · Ứng dụng thực & CEX (02–05/2027)", "Phase 5 · Utility & CEX (Feb–May 2027)"),
     [T("DEV-501", "P0", "wa", "TonTV · SceneDeal · FamilyWallet", "2027-02-01 10:00",
        L("TonTV·SceneDeal 결제·멤버십 연동 출시", "Ra mắt thanh toán & membership STAMPY trên TonTV · SceneDeal", "Launch STAMPY payments & membership on TonTV · SceneDeal"),
        L("월 STAMPY 결제 1,000건", "1,000 giao dịch STAMPY/tháng", "1,000 STAMPY payments/month")),
      T("DEV-502", "P1", "be", "Burn report job", "2027-03-01 10:00",
        L("매달 1일 공개 소각 자동 리포트(결제 매출 40% 바이백)", "Báo cáo đốt tự động ngày 1 hàng tháng (buyback 40% doanh thu thanh toán)", "Monthly 1st auto burn report (40% of payment revenue bought back)"),
        L("3개월 연속 자동 생성", "Tự tạo 3 tháng liên tiếp", "Generated 3 months in a row")),
      T("DEV-503", "P1", "sc", "CertiK / Hacken / SolidProof", "2027-03-15 18:00",
        L("외부 보안 감사 계약 및 리포트 공개(토큰·스테이킹·베스팅)", "Ký audit bảo mật bên ngoài & công khai báo cáo (token · staking · vesting)", "External security audit signed & report published (token · staking · vesting)"),
        L("Critical/High 0건", "0 lỗi Critical/High", "0 Critical/High findings"))],
     [T("OPS-501", "P0", "fi", "Burn receipt", "2027-03-01 20:00",
        L("매달 1일 소각 영수증 공지", "Công bố biên nhận đốt ngày 1 hàng tháng", "Publish the burn receipt on the 1st of each month"),
        L("3개월 연속", "3 tháng liên tiếp", "3 months in a row")),
      T("OPS-502", "P1", "mm", "CEX listing dossier", "2027-04-01 18:00",
        L("중형 거래소 협의 자료: 풀 USDT $25만+, 일 거래 $3만~5만, 홀더 5,000명+ 근거", "Hồ sơ đàm phán CEX hạng trung: USDT pool ≥ $250k, volume $30–50k/ngày, ≥ 5,000 holder", "Mid-tier CEX dossier: pool USDT ≥ $250k, $30–50k daily volume, ≥ 5,000 holders"),
        L("스코어카드 8항목 중 6항목 '통과'", "6/8 tiêu chí scorecard đạt", "6 of 8 scorecard items passing"))]),
]


def phase_for(today):
    cur = PHASES[0]
    for ph in PHASES:
        if today >= ph[0]:
            cur = ph
    return cur


def analyze(dex, chain, mk, prev):
    price = chain["price_onchain"]
    pp = (prev or {}).get("snapshot", {})
    d_price = pct(price, pp.get("price"))
    d_pool = (chain["pool_usdt"] - pp["pool_usdt"]) if pp.get("pool_usdt") else None
    d_pool_pct = (d_pool / pp["pool_usdt"] * 100) if d_pool is not None and pp.get("pool_usdt") else None
    wal = wallet_items(chain, pp, price)
    whale_sell = sum(-w["d_usd"] for w in wal if w["kind"] == "whale" and w["d_usd"] < 0)
    whale_tokens = max([abs(w["d_stampy"]) for w in wal if w["kind"] == "whale"] or [0])
    top_move = any(abs(w["d_stampy"]) >= 1 for w in wal if w["kind"] == "top6")
    c24 = dex.get("chg_h24") or 0
    buys, sells = dex.get("buys_h24") or 0, dex.get("sells_h24") or 0
    R = []
    if (d_price is not None and d_price <= -15) or top_move or (d_pool_pct is not None and d_pool_pct <= -20):
        level = "red"
        if d_price is not None and d_price <= -15:
            R.append(L("30분 가격 %s" % sp(d_price), "Giá 30 phút %s" % sp(d_price), "30-min price %s" % sp(d_price)))
        if top_move:
            R.append(L("상위 6지갑 이동 감지", "Phát hiện ví top 6 di chuyển", "Top-6 wallet movement"))
        if d_pool_pct is not None and d_pool_pct <= -20:
            R.append(L("풀 USDT %s (유동성 제거 의심)" % sp(d_pool_pct), "USDT trong pool %s (nghi rút thanh khoản)" % sp(d_pool_pct), "Pool USDT %s (possible liquidity pull)" % sp(d_pool_pct)))
    elif (d_price is not None and d_price <= -10) or whale_tokens >= 1_000_000 or (d_pool_pct is not None and d_pool_pct <= -10):
        level = "orange"
        if d_price is not None and d_price <= -10:
            R.append(L("30분 가격 %s" % sp(d_price), "Giá 30 phút %s" % sp(d_price), "30-min price %s" % sp(d_price)))
        if whale_tokens >= 1_000_000:
            R.append(L("고래 %s개 이동" % format(int(whale_tokens), ","), "Cá voi chuyển %s token" % format(int(whale_tokens), ","), "Whale moved %s tokens" % format(int(whale_tokens), ",")))
        if d_pool_pct is not None and d_pool_pct <= -10:
            R.append(L("풀 USDT %s" % sp(d_pool_pct), "USDT trong pool %s" % sp(d_pool_pct), "Pool USDT %s" % sp(d_pool_pct)))
    elif (d_price is not None and d_price <= -5) or whale_sell >= 1000 or c24 <= -8 or sells > max(3, buys * 2):
        level = "yellow"
        if d_price is not None and d_price <= -5:
            R.append(L("30분 가격 %s" % sp(d_price), "Giá 30 phút %s" % sp(d_price), "30-min price %s" % sp(d_price)))
        if whale_sell >= 1000:
            R.append(L("고래 매도 약 %s" % usd(whale_sell), "Cá voi bán khoảng %s" % usd(whale_sell), "Whale selling ~%s" % usd(whale_sell)))
        if c24 <= -8:
            R.append(L("24시간 %s" % sp(c24), "24 giờ %s" % sp(c24), "24h %s" % sp(c24)))
        if sells > max(3, buys * 2):
            R.append(L("24시간 매도 %d건 vs 매수 %d건" % (sells, buys), "24h: %d lệnh bán vs %d lệnh mua" % (sells, buys), "24h sells %d vs buys %d" % (sells, buys)))
    else:
        level = "green"
        R.append(L("큰 이상 없음 — 30분 변동·고래·풀 모두 정상 범위", "Không có bất thường — biến động 30 phút, cá voi, pool đều trong ngưỡng", "No anomalies — 30-min move, whales and pool all within limits"))
    brief = {
        "red": L("15분 안에 사실 확인 → 30분 안에 공지 → 모든 매수·유동성 작업은 MEV 차단 통로로만.",
                 "Xác minh trong 15 phút → thông báo trong 30 phút → mọi lệnh mua/thanh khoản chỉ qua kênh chống MEV.",
                 "Verify within 15 min → disclose within 30 min → every buy/LP action via MEV-protected RPC only."),
        "orange": L("광고·KOL 즉시 중단, Band 2 매수벽 잔량 확인, 고래 지갑 1분 단위 감시.",
                    "Dừng ngay quảng cáo/KOL, kiểm tra USDT còn ở Band 2, giám sát ví cá voi theo từng phút.",
                    "Halt ads/KOL now, check Band 2 bid-wall balance, watch whale wallets minute by minute."),
        "yellow": L("큰 주문·광고 집행은 멈추고 감시 빈도를 2배로. 일정은 유지.",
                    "Tạm dừng lệnh lớn & quảng cáo, tăng gấp đôi tần suất giám sát. Giữ nguyên lịch.",
                    "Pause large orders & ad spend, double monitoring frequency. Schedule unchanged."),
        "green": L("이번 주 실행표(잠금·감시·공지·3단 밴드)대로 진행합니다.",
                   "Chạy đúng lịch tuần này (khóa · giám sát · thông báo · 3 band).",
                   "Execute this week's plan (lock · watch · announce · 3-band)."),
    }[level]
    return {"level": level, "reasons": R, "brief": brief,
            "delta_30m": {"price_pct": d_price, "pool_usdt": d_pool, "pool_usdt_pct": d_pool_pct,
                          "whale_sell_usd": whale_sell, "whale_max_tokens": whale_tokens},
            "wallets": wal}


def make_plans(level, price, stages, mk):
    st = {s["stage"]: s for s in stages}
    f = lambda v: ("%.1f%%" % v) if v is not None else "—"
    now10, a10, b10, c10 = (st[k]["sell10k_pct"] for k in ("now", "A", "B", "C"))
    bd = st["B"]["bands"]; cd = st["C"]["bands"]
    if level in ("red", "orange"):
        A = {"key": "A", "title": L("플랜 A · 15분 사실 확인 → 30분 공지", "Kế hoạch A · Xác minh 15 phút → thông báo 30 phút", "Plan A · Verify in 15 min → disclose in 30"),
             "summary": L("감시봇 경보(지갑·금액·tx)를 확인하고 사실만 공지합니다.", "Kiểm tra cảnh báo của bot (ví · số tiền · tx) và chỉ công bố sự thật.", "Confirm the watcher alert (wallet · amount · tx) and publish facts only."),
             "action": L("MM팀장 확인 → 대표님 승인 → TG·X 동시 게시. 가격 약속·'지금 사세요' 금지.", "Trưởng MM xác minh → CEO duyệt → đăng đồng thời TG · X. Cấm hứa giá / 'mua ngay'.", "MM lead verifies → CEO approves → post on TG · X together. No price promises / 'buy now'."),
             "budget": "$0", "deadline": L("경보 후 30분", "30 phút sau cảnh báo", "30 min after alert"),
             "expected": L("루머보다 사실이 먼저 퍼져 추종 매도를 줄입니다.", "Sự thật lan nhanh hơn tin đồn, giảm bán theo đám đông.", "Facts beat rumors and reduce copy-cat selling.")}
        B = {"key": "B", "title": L("플랜 B · Band 2 매수벽 재충전", "Kế hoạch B · Nạp lại tường mua Band 2", "Plan B · Refill the Band 2 bid wall"),
             "summary": L("$0.0016–0.0021 USDT 단면 매수벽이 소진됐는지 확인하고 같은 금액으로 다시 깝니다.", "Kiểm tra tường mua USDT một chiều $0.0016–0.0021 đã bị ăn chưa và nạp lại cùng số tiền.", "Check whether the single-sided USDT wall at $0.0016–0.0021 was consumed and refill the same amount."),
             "action": L("Safe 제안 → 3/5 서명 → MEV 차단 통로 실행.", "Đề xuất Safe → 3/5 chữ ký → thực thi qua kênh chống MEV.", "Safe proposal → 3/5 signatures → execute via MEV-protected RPC."),
             "budget": usd(st["A"]["bands"][1]["usdt"]) + " ~ " + usd(bd[1]["usdt"]), "deadline": L("오늘 안", "Trong hôm nay", "Today"),
             "expected": L("추가 투매가 와도 해당 구간에서 풀 공식이 자동으로 받아 줍니다.", "Nếu bị xả tiếp, công thức pool sẽ tự hấp thụ trong vùng giá đó.", "Further dumping gets absorbed automatically in that price zone.")}
        C = {"key": "C", "title": L("플랜 C · B단계 $5만 앞당기기", "Kế hoạch C · Đẩy sớm giai đoạn B $50k", "Plan C · Pull Stage B ($50k) forward"),
             "summary": L("12/28 예정 3단 밴드 +$50,000을 48시간 안에 앞당겨 배치합니다.", "Đưa 3 band +$50,000 (dự kiến 28/12) vào sớm trong vòng 48 giờ.", "Deploy the 3-band +$50,000 planned for Dec 28 within 48h."),
             "action": L("재무팀 USDT 준비 → DEV-301 티켓 앞당김.", "Tài chính chuẩn bị USDT → đẩy ticket DEV-301 lên trước.", "Finance readies USDT → pull ticket DEV-301 forward."),
             "budget": "$50,000", "deadline": L("48시간 안", "Trong 48 giờ", "Within 48h"),
             "expected": L("$1만 매도 충격 %s → %s." % (f(now10), f(b10)), "Tác động bán $10k %s → %s." % (f(now10), f(b10)), "$10k sell impact %s → %s." % (f(now10), f(b10)))}
    else:
        A = {"key": "A", "title": L("플랜 A · 자물쇠 먼저 + 3단 밴드 시범($3,500)", "Kế hoạch A · Khóa trước + thử 3 band ($3,500)", "Plan A · Lock first + 3-band pilot ($3,500)"),
             "summary": L("LP NFT UNCX 2년 잠금 + 상위 6지갑 공개 + $2,800로 3단 밴드 리허설.", "Khóa LP NFT 2 năm qua UNCX + công khai 6 ví top + tập dượt 3 band với $2,800.", "2-year UNCX LP lock + disclose top-6 wallets + rehearse the 3-band setup with $2,800."),
             "action": L("DEV-104 → DEV-105 → OPS-101 순서.", "Thứ tự: DEV-104 → DEV-105 → OPS-101.", "Order: DEV-104 → DEV-105 → OPS-101."),
             "budget": "$3,500 ($494 info · $110 lock · $96 gas · $2,800 bands)", "deadline": L("2026-12-15 20:00", "20:00 15/12/2026", "2026-12-15 20:00"),
             "expected": L("'먹튀' 루머 근거 제거. $1만 매도 충격 %s → %s." % (f(now10), f(a10)), "Xóa bỏ cơ sở tin đồn 'rug'. Tác động bán $10k %s → %s." % (f(now10), f(a10)), "Removes the 'rug' narrative. $10k sell impact %s → %s." % (f(now10), f(a10)))}
        B = {"key": "B", "title": L("플랜 B · 3단 밴드 +$50,000 (12/28)", "Kế hoạch B · 3 band +$50,000 (28/12)", "Plan B · 3-band +$50,000 (Dec 28)"),
             "summary": L("Band1 %s / Band2 %s USDT + Band3 STAMPY %s개 (Safe 보관)." % (usd(bd[0]["usdt"]), usd(bd[1]["usdt"]), format(int(bd[2]["stampy"]), ",")),
                          "Band1 %s / Band2 %s USDT + Band3 %s STAMPY (giữ trong Safe)." % (usd(bd[0]["usdt"]), usd(bd[1]["usdt"]), format(int(bd[2]["stampy"]), ",")),
                          "Band1 %s / Band2 %s USDT + Band3 %s STAMPY (held by the Safe)." % (usd(bd[0]["usdt"]), usd(bd[1]["usdt"]), format(int(bd[2]["stampy"]), ","))),
             "action": L("DEV-301 + DEV-302(리밸런싱 제안 봇).", "DEV-301 + DEV-302 (bot đề xuất tái cân bằng).", "DEV-301 + DEV-302 (rebalance proposal bot)."),
             "budget": "$50,000", "deadline": L("2026-12-28", "28/12/2026", "2026-12-28"),
             "expected": L("$1만 매도 충격 %s → %s, ±2%% 깊이 %s." % (f(now10), f(b10), usd(st["B"]["depth_plus2_usd"] + st["B"]["depth_minus2_usd"])),
                           "Tác động bán $10k %s → %s, độ sâu ±2%% %s." % (f(now10), f(b10), usd(st["B"]["depth_plus2_usd"] + st["B"]["depth_minus2_usd"])),
                           "$10k sell impact %s → %s, ±2%% depth %s." % (f(now10), f(b10), usd(st["B"]["depth_plus2_usd"] + st["B"]["depth_minus2_usd"])))}
        C = {"key": "C", "title": L("플랜 C · 풀 패키지 +$90,000 (01/20) + 알리기", "Kế hoạch C · Gói đầy đủ +$90,000 (20/01) + truyền thông", "Plan C · Full package +$90,000 (Jan 20) + awareness"),
             "summary": L("누적 $142,800을 3단 밴드에, 1월 트렌딩 주간 $4,500 홍보.", "Lũy kế $142,800 vào 3 band, chi $4,500 cho tuần trending tháng 1.", "Cumulative $142,800 in 3 bands, $4,500 January trending week."),
             "action": L("DEV-402 + OPS-402.", "DEV-402 + OPS-402.", "DEV-402 + OPS-402."),
             "budget": "$90,000 + $4,500", "deadline": L("2027-01-20", "20/01/2027", "2027-01-20"),
             "expected": L("$1만 매도 충격 %s → %s. CEX 협의 체력의 바닥." % (f(now10), f(c10)), "Tác động bán $10k %s → %s. Nền tảng để đàm phán CEX." % (f(now10), f(c10)), "$10k sell impact %s → %s. Baseline strength for CEX talks." % (f(now10), f(c10)))}
    if mk and mk["BNB"]["chg24"] <= -5:
        C["note"] = L("BNB 24시간 %s — 홍보 집행은 BNB 안정 후로 미룹니다." % sp(mk["BNB"]["chg24"]),
                      "BNB 24h %s — hoãn chi truyền thông đến khi BNB ổn định." % sp(mk["BNB"]["chg24"]),
                      "BNB 24h %s — hold promo spend until BNB stabilises." % sp(mk["BNB"]["chg24"]))
    return [A, B, C]


HEAD = {"dev": L("개발팀 (컨트랙트·지갑·백엔드)", "Team Dev (hợp đồng · ví · backend)", "Dev team (contracts · wallet · backend)"),
        "ops": L("운영팀 (커뮤니티·마케팅·재무)", "Team Vận hành (cộng đồng · marketing · tài chính)", "Ops team (community · marketing · finance)")}
LBL = {"ko": {"to": "STAMPY MM팀장 → ", "st": "현재 판단", "ph": "단계", "ow": "담당", "tl": "도구/컨트랙트", "du": "기한", "dod": "완료 기준(DoD)",
              "pr": "원칙: 자전거래 0 · 잠금 먼저 · 사실만 공지 · 큰 주문은 잘게 + MEV 차단 통로 · 모든 시간은 UTC+7"},
       "vi": {"to": "Trưởng nhóm MM STAMPY → ", "st": "Đánh giá hiện tại", "ph": "Giai đoạn", "ow": "Phụ trách", "tl": "Công cụ/Hợp đồng", "du": "Hạn", "dod": "Tiêu chí hoàn thành (DoD)",
              "pr": "Nguyên tắc: 0 wash trading · khóa trước · chỉ công bố sự thật · lệnh lớn chia nhỏ + kênh chống MEV · mọi giờ theo UTC+7"},
       "en": {"to": "STAMPY MM lead → ", "st": "Current status", "ph": "Phase", "ow": "Owner", "tl": "Tool/contract", "du": "Due", "dod": "Definition of done",
              "pr": "Rules: zero wash trading · lock first · facts only · split large orders + MEV-protected RPC · all times UTC+7"}}


def directives(today, level, an):
    _, phase, dev, ops = phase_for(today)
    dev, ops = list(dev), list(ops)
    if level in ("yellow", "orange", "red"):
        dev.insert(0, T("DEV-000", "P0", "be", "Watcher logs · BscScan", "+30 min",
                        L("[긴급] 경보 원인(지갑·금액·tx 해시)을 MM팀장에게 보고. 대응 거래는 MEV 차단 통로로만.", "[KHẨN] Báo cáo nguyên nhân cảnh báo (ví · số tiền · tx hash) cho Trưởng MM. Mọi giao dịch phản ứng chỉ qua kênh chống MEV.", "[URGENT] Report the alert cause (wallet · amount · tx hash) to the MM lead. Any response trade via MEV-protected RPC only."),
                        L("15분 안 보고서 1건 · tx 링크 포함", "1 báo cáo trong 15 phút · có link tx", "1 report within 15 min · tx links included")))
        ops.insert(0, T("OPS-000", "P0", "cm", "Telegram · X", "+30 min",
                        L("[긴급] 사실 확인 전 침묵, 확인 후 30분 안에 사실만 공지. 가격 약속·'지금 사세요' 금지.", "[KHẨN] Im lặng trước khi xác minh; sau khi xác minh, công bố sự thật trong 30 phút. Cấm hứa giá / 'mua ngay'.", "[URGENT] Stay silent until verified; then post facts only within 30 min. No price promises / 'buy now'."),
                        L("공지 1건(3개 국어) · 법무 확인", "1 thông báo (3 ngôn ngữ) · pháp chế duyệt", "1 notice (3 languages) · legal check")))
    stamp = now_local().strftime("%m/%d %H:%M")

    def ticket_line(lang, i, t):
        lb = LBL[lang]
        return ("%d) [%s] %s · %s\n   %s: %s | %s: %s | %s: %s\n   %s: %s" % (
            i + 1, t["priority"], t["id"], t["title"][lang], lb["ow"], OWNERS[t["owner"]][lang], lb["tl"], t["tool"], lb["du"], t["due"], lb["dod"], t["dod"][lang]))

    def msg(team, items):
        out = {}
        for lang in ("ko", "vi", "en"):
            lb = LBL[lang]
            lines = ["[%s%s] %s (UTC+7)" % (lb["to"], HEAD[team][lang], stamp),
                     "%s: %s — %s" % (lb["st"], LEVELS[level][lang], an["brief"][lang]),
                     "%s: %s" % (lb["ph"], phase[lang]), ""]
            lines += [ticket_line(lang, i, t) for i, t in enumerate(items)]
            lines += ["", lb["pr"]]
            out[lang] = "\n".join(lines)
        return out

    for t in dev + ops:
        t["owner_label"] = OWNERS[t["owner"]]
    return phase, dev, ops, msg("dev", dev), msg("ops", ops)


def history_row(t, chain, dex, mk, level, s10):
    return {"t": t.strftime("%Y-%m-%d %H:%M"), "price": round(chain["price_onchain"], 8),
            "pool_usdt": round(chain["pool_usdt"], 2), "vol24": dex.get("vol_h24"),
            "bnb24": round(mk["BNB"]["chg24"], 2) if mk else None, "level": level,
            "sell10k_pct": round(s10, 2) if s10 is not None else None}


def main():
    prev = None
    if os.path.exists(OUT):
        try:
            prev = json.load(open(OUT, encoding="utf-8"))
        except Exception:
            prev = None
    errors, sources = [], {}
    dex = chain = mk = hold = None
    try:
        dex = collect_dex(); sources["dex"] = "dexscreener"
    except Exception as e:
        errors.append("dexscreener: %s" % e)
    try:
        chain = collect_chain(); sources["chain"] = "bsc-rpc"
    except Exception as e:
        errors.append("bsc-rpc: %s" % e)
    try:
        mk, src = collect_market(); sources["market"] = src
    except Exception as e:
        errors.append("market: %s" % e)
    try:
        hold = collect_holders(); sources["holders"] = "goplus"
    except Exception as e:
        errors.append("goplus: %s" % e)
    if prev:  # carry forward the last good value of any failed collector
        ps = prev.get("snapshot", {})
        dex = dex or ps.get("dex"); mk = mk or ps.get("market"); hold = hold or ps.get("holders")
        if chain is None and ps.get("pool_usdt"):
            chain = {"block": ps.get("block"), "pool_usdt": ps["pool_usdt"], "pool_stampy": ps["pool_stampy"],
                     "price_onchain": ps["price"], "tick": ps.get("tick"), "liquidity_L": ps.get("liquidity_L"),
                     "wallets": ps.get("wallets", {})}
    if not dex or not chain:
        print("collect failed:", errors, file=sys.stderr); sys.exit(1)
    # old (V5) snapshots stored Korean labels as plain strings -> refresh labels from config
    for k, a, label, kind in WALLETS:
        if k in chain["wallets"]:
            chain["wallets"][k]["label"] = label
    p = chain["price_onchain"]
    an = analyze(dex, chain, mk, prev)
    try:
        live_m = collect_live_metrics(chain); sources["live_metrics"] = "geckoterminal"
    except Exception as e:
        live_m = None; errors.append("live_metrics: %s" % e)
    pos = full_range(chain)
    dm = depth_matrix(pos, p)
    kp = mm_kpis(chain, dex, pos, p)
    stages = stage_scenarios(chain, p)
    s10 = next(r["sell"]["impact_pct"] for r in dm if r["size_usd"] == 10000)
    t = now_local()
    phase, dev, ops, dev_copy, ops_copy = directives(t.strftime("%Y-%m-%d"), an["level"], an)
    plans = make_plans(an["level"], p, stages, mk)
    lvl = LEVELS[an["level"]]
    one_line = {lg: "%s — %s" % (lvl[lg], an["brief"][lg]) for lg in ("ko", "vi", "en")}
    headline = {
        "ko": "%s · 가격 $%.7f · 풀 USDT %s · $1만 매도 %s · ±2%% 깊이 %s" % (lvl["ko"], p, usd(chain["pool_usdt"]), sp(s10), usd(kp["depth_2pct_total_usd"])),
        "vi": "%s · Giá $%.7f · USDT pool %s · Bán $10k %s · Độ sâu ±2%% %s" % (lvl["vi"], p, usd(chain["pool_usdt"]), sp(s10), usd(kp["depth_2pct_total_usd"])),
        "en": "%s · Price $%.7f · Pool USDT %s · $10k sell %s · ±2%% depth %s" % (lvl["en"], p, usd(chain["pool_usdt"]), sp(s10), usd(kp["depth_2pct_total_usd"])),
    }
    snapshot = {"price": p, "price_dex": dex["price"], "pool_usdt": chain["pool_usdt"],
                "pool_stampy": chain["pool_stampy"], "liquidity_L": chain["liquidity_L"], "tick": chain.get("tick"),
                "block": chain["block"], "dex": dex, "market": mk, "holders": hold, "wallets": chain["wallets"]}
    hist = []
    for h in (prev or {}).get("history", []):
        if "level" not in h:  # migrate V5 rows
            g = h.get("grade")
            h = {k: v for k, v in h.items() if k not in ("grade", "summary")}
            h["level"] = LEGACY_GRADE.get(g, "green")
        hist.append(h)
    hist.append(history_row(t, chain, dex, mk, an["level"], s10))
    hist = hist[-48:]
    feed = {
        "schema": 6,
        "languages": ["ko", "vi", "en"],
        "updated_at": t.strftime("%Y-%m-%d %H:%M:%S"), "timezone": "Asia/Saigon (UTC+7)",
        "updated_at_iso": t.isoformat(timespec="seconds"),
        "next_update_hint_min": 30,
        "pair": PAIR, "token": STAMPY, "fee_tier": FEE, "tick_spacing": 50,
        "sources": sources, "errors": errors,
        "snapshot": snapshot,
        "verdict": an["level"],
        "verdict_label": lvl,
        "one_line_brief": one_line,
        "headline": headline,
        "reasons": an["reasons"],
        "delta_30m": an["delta_30m"],
        "depth_matrix": dm,
        "mm_kpis": kp,
        "band_stages": stages,
        "market_signals": market_items(mk) if mk else [],
        "wallet_signals": an["wallets"],
        "plans": plans,
        "phase": phase,
        "dev_directives": dev, "ops_directives": ops,
        "dev_copy_text": dev_copy, "ops_copy_text": ops_copy,
        "history": hist,
        "live_metrics": live_m,
        "disclaimer": L("공개 온체인·시장 데이터 기반 MM 운영 메모입니다. 투자 권유·가격 보장이 아니며, 자전거래·매수 담합을 권하지 않습니다.",
                        "Ghi chú vận hành MM dựa trên dữ liệu on-chain & thị trường công khai. Không phải khuyến nghị đầu tư hay cam kết giá; không khuyến khích wash trading hay thông đồng mua.",
                        "MM operations memo based on public on-chain & market data. Not investment advice or a price guarantee; we do not endorse wash trading or coordinated buying."),
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(feed, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, OUT)
    print("ok", feed["updated_at"], headline["en"], "errors=%d" % len(errors))


if __name__ == "__main__":
    main()
