#!/usr/bin/env python3
"""STAMPY 30-minute MM live feed (standard library only).

Layer 1  Data Collector : DexScreener, BSC RPC (pool + whale wallets), BNB/BTC/CAKE market.
Layer 2  MM Team Lead   : 30-minute deltas, grade, Plan A/B/C, dev/ops directives, 48-slot history.
Output: data/live-feed.json  (public file - contains only public on-chain/market data).
"""
import json, math, os, sys, time, urllib.request, datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "live-feed.json")
TZ = datetime.timezone(datetime.timedelta(hours=7))

PAIR = "0x288Dc52188e9aFe9A6842D98d1646F3d262ca323"
USDT = "0x55d398326f99059fF775485246999027B3197955"
STAMPY = "0x9e2A6BC92Da5a3b073C753C31a18e4fbAC09a471"
RPCS = ["https://bsc-dataseed.binance.org", "https://bsc-dataseed1.defibit.io", "https://bsc-dataseed1.ninicoin.io"]
FEE = 0.0025
WALLETS = [  # (key, address, label, kind)
    ("b89c", "0xb89cca524eed480d343eca8791fd3a8ed1957793", "12/07 분할 매도 고래 (0xb89c…7793)", "whale"),
    ("f648", "0xf648f8e889cd901b1d191289ca826e1a340c3c2d", "12/10 매도 지갑 (0xf648…3c2d)", "whale"),
    ("d167", "0xd167cf218a232f7d8d2bc7c98b19d7425f87c89f", "봇 패턴 지갑 (0xd167…c89f)", "whale"),
    ("lp", "0x23759ffce353fd4014924b562e02ed9dd0c50aea", "LP NFT #7817341 보유 지갑", "lp"),
    ("top1", "0x22a69d6db2c1115ab509ec5c750e1cb35e2eabca", "상위1 · 커뮤니티 40%", "top6"),
    ("top2", "0xa72fa8f4f3cfd01c6ae00e7552ab3d46c7d4463b", "상위2 · 생태계 20%", "top6"),
    ("top3", "0x74fee29a6f2404df108c99307612e3283eaa2e36", "상위3 · 팀 15%", "top6"),
    ("top4", "0xf9a7ebf24b0b4d0c906665774b518ac001efed2e", "상위4 · 시드 10%", "top6"),
    ("top5", "0x19efb86fc9f89ff9484279fddcdcae5b2a3629a9", "상위5 · 유동성 9.5%", "top6"),
    ("top6", "0xe63d6e9136cb0a07dcea2e94b4546d9165eb036f", "상위6 · 전략 5%", "top6"),
]
UA = {"User-Agent": "stampy-mm-feed/1.0", "Accept": "application/json", "Content-Type": "application/json"}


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
        "chg_h1": p.get("priceChange", {}).get("h1"),
        "chg_h6": p.get("priceChange", {}).get("h6"),
        "chg_h24": p.get("priceChange", {}).get("h24"),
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
        except Exception as e:  # sequential fallback on the same endpoint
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
             ("eth_call", [{"to": PAIR, "data": "0x3850c7bd"}, "latest"]),
             ("eth_call", [{"to": PAIR, "data": "0x1a686502"}, "latest"])]
    for _, a, _, _ in WALLETS:
        calls.append(("eth_call", [_bal_call(STAMPY, a), "latest"]))
        calls.append(("eth_call", [_bal_call(USDT, a), "latest"]))
    r = rpc_batch(calls)
    sq = int(r[3][2:66], 16)
    price = 1 / ((sq / 2 ** 96) ** 2)  # token0 = USDT, token1 = STAMPY
    out = {"block": int(r[0], 16), "pool_usdt": int(r[1], 16) / 1e18, "pool_stampy": int(r[2], 16) / 1e18,
           "price_onchain": price, "liquidity_L": int(r[4], 16) / 1e18, "wallets": {}}
    for i, (k, a, label, kind) in enumerate(WALLETS):
        out["wallets"][k] = {"address": a, "label": label, "kind": kind,
                             "stampy": int(r[5 + 2 * i], 16) / 1e18, "usdt": int(r[6 + 2 * i], 16) / 1e18}
    return out


def collect_market():
    syms = ["BNBUSDT", "BTCUSDT", "CAKEUSDT"]
    q = "?symbols=" + urllib.request.quote(json.dumps(syms, separators=(",", ":")))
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


# ------------------------------------------------------------ pool math (x*y=k, V3 ranges)
def swap(positions, p, amt, side):
    a, s = amt * (1 - FEE), math.sqrt(p)
    for _ in range(50):
        if a <= 1e-9:
            break
        P = s * s
        if side == "sell":
            L = sum(q[0] for q in positions if q[1] < P <= q[2])
            bs = [b for q in positions for b in (q[1], q[2]) if b < P * (1 - 1e-12)]
            nb = max(bs) if bs else 0
            need = L * (1 / math.sqrt(nb) - 1 / s) if nb > 0 else math.inf
            if a <= need:
                s = 1 / (1 / s + a / L); a = 0
            else:
                a -= need; s = math.sqrt(nb) * (1 - 1e-13)
        else:
            L = sum(q[0] for q in positions if q[1] <= P < q[2])
            bs = [b for q in positions for b in (q[1], q[2]) if b > P * (1 + 1e-12) and b != math.inf]
            nb = min(bs) if bs else math.inf
            need = L * (math.sqrt(nb) - s) if nb != math.inf else math.inf
            if a <= need:
                s = s + a / L; a = 0
            else:
                a -= need; s = math.sqrt(nb) * (1 + 1e-13)
    return s * s


def depth(chain):
    p, x, y = chain["price_onchain"], chain["pool_usdt"], chain["pool_stampy"]
    Lf = math.sqrt(x * y)
    full = [(Lf, 0.0, math.inf)]
    res = {"sell10k_now": (swap(full, p, 10000 / p, "sell") / p - 1) * 100}
    if 0.0018 < p < 0.005:
        Lc = 50000 / (math.sqrt(p) - math.sqrt(0.0018))
        res["sell10k_v3_50k"] = (swap(full + [(Lc, 0.0018, 0.005)], p, 10000 / p, "sell") / p - 1) * 100
        Lc2 = 140000 / (math.sqrt(p) - math.sqrt(0.0018))
        res["sell10k_v3_140k"] = (swap(full + [(Lc2, 0.0018, 0.005)], p, 10000 / p, "sell") / p - 1) * 100
    lo, hi = 0.0, 5e6
    if p < 0.003:
        for _ in range(70):
            m = (lo + hi) / 2
            if swap(full, p, m, "buy") < 0.003: lo = m
            else: hi = m
        res["buy_to_0003"] = lo
    return res


# ------------------------------------------------------------ Layer 2: MM team lead engine
def pct(a, b):
    return None if (a is None or b in (None, 0)) else (a / b - 1) * 100


def market_items(mk):
    def tone(c):
        return "오름" if c > 0.5 else ("내림" if c < -0.5 else "옆걸음")
    items = []
    b = mk["BNB"]; c = b["chg24"]
    items.append({"name": "BNB (BSC 기본 코인)", "price": b["price"], "chg24": c,
                  "impact": "높음" if abs(c) >= 3 else "보통",
                  "easy": "BNB는 STAMPY가 사는 동네(BSC)의 돈입니다. " + (
                      "BNB가 많이 빠지면 동네 손님 지갑도 얇아져 STAMPY 매수가 줄어듭니다. 큰 주문은 미루고 감시를 강화합니다." if c <= -3 else
                      "BNB가 힘차게 오르면 BSC로 돈이 들어옵니다. 간판·홍보를 이때 몰아서 보여 줍니다." if c >= 3 else
                      "BNB가 " + tone(c) + " 중이라 STAMPY에 주는 바람은 약합니다. 계획대로 갑니다.")})
    t = mk["BTC"]; c = t["chg24"]
    items.append({"name": "BTC (코인 시장 전체 분위기)", "price": t["price"], "chg24": c,
                  "impact": "보통" if abs(c) >= 3 else "낮음",
                  "easy": "BTC는 코인 시장의 날씨입니다. " + (
                      "비가 옵니다(하락). 사람들이 작은 코인부터 팔 수 있으니 광고비 집행을 하루 미룹니다." if c <= -3 else
                      "해가 납니다(상승). 새 손님이 늘기 쉬운 날입니다." if c >= 3 else
                      "날씨가 무난합니다. STAMPY 자체 일정이 더 중요합니다.")})
    k = mk["CAKE"]; c = k["chg24"]
    items.append({"name": "CAKE (팬케익스왑 거래소 활기)", "price": k["price"], "chg24": c,
                  "impact": "보통" if abs(c) >= 4 else "낮음",
                  "easy": "CAKE는 STAMPY가 상장된 팬케익스왑 가게의 인기입니다. " + (
                      "가게 손님이 줄고 있습니다. 우리 쪽 홍보는 신뢰(잠금·정보) 중심으로 합니다." if c <= -4 else
                      "가게가 북적입니다. 인기 목록 노출 효과가 커지는 때입니다." if c >= 4 else
                      "가게 분위기는 평소와 같습니다.")})
    return items


def wallet_items(chain, prev, price):
    out = []
    pw = (prev or {}).get("wallets", {})
    for k, w in chain["wallets"].items():
        before = pw.get(k, {})
        ds = w["stampy"] - before.get("stampy", w["stampy"])
        du = w["usdt"] - before.get("usdt", w["usdt"])
        usd = ds * price
        if w["kind"] == "top6":
            impact = "높음" if abs(ds) >= 1 else "낮음"
            easy = ("큰 지갑에서 코인이 움직였습니다. 어디로 갔는지 즉시 확인하고 공지 여부를 정합니다." if abs(ds) >= 1
                    else "잠금 전이지만 30분 동안 움직임이 없습니다. 판매 잠금(베스팅)으로 옮기면 이 줄은 ‘안전’이 됩니다.")
        elif w["kind"] == "lp":
            impact = "높음"
            easy = "이 지갑이 물통 전체(LP NFT)를 들고 있습니다. UNCX 2년 잠금 전까지는 외부 사람들이 가장 무서워하는 지점입니다."
        else:
            impact = "높음" if abs(usd) >= 1000 or abs(du) >= 1000 else ("보통" if abs(usd) >= 200 else "낮음")
            if usd <= -200:
                easy = "최근 30분 STAMPY 약 $%s어치를 줄였습니다(매도 가능성). 감시봇 경보·사실 공지를 준비합니다." % format(round(-usd), ",")
            elif usd >= 200:
                easy = "최근 30분 STAMPY 약 $%s어치를 늘렸습니다(재매수 가능성). 추격 매수하지 않고 계획대로 갑니다." % format(round(usd), ",")
            else:
                easy = "최근 30분 큰 움직임 없음. 계속 지켜봅니다."
        out.append({"key": k, "label": w["label"], "address": w["address"], "kind": w["kind"],
                    "stampy": w["stampy"], "usdt": w["usdt"], "d_stampy": ds, "d_usdt": du,
                    "d_usd": usd, "impact": impact, "easy": easy})
    return out


PHASES = [  # (start date, phase name, dev directives, ops directives)
    ("2026-12-01", "잠금·감시 준비 (12/14~12/15)",
     ["12/14(월) 09:00 기존 $3,500 봇을 점검하고 운영 방식을 ‘감시 전용’으로 바꿔 주세요. 사고팔기 반복 주문은 0건이어야 합니다.",
      "12/14(월) 12:00 고래 감시봇을 켜 주세요: 0xb89c·0xf648·0xd167·상위 6지갑·LP 지갑, $1,000 이상 매도, 1시간 −5%, LP 변동 → 텔레그램 30초 안 알림.",
      "12/14(월) 18:00 Safe 멀티시그 3/5를 만들어 주세요(대표님·톤코퍼레이션·원컴퍼니재단 2명·외부 1명). 주소를 MM팀장에게 공유.",
      "12/15(화) 11:00 LP NFT #7817341을 UNCX V3 락커에 2년 잠금(0.25 BNB). 잠금 트랜잭션 링크를 운영팀에 즉시 전달.",
      "모든 바이백·유동성 거래는 앞치기 차단 통로 https://bscrpc.pancakeswap.finance 로만 보내도록 지갑·서버 RPC 설정을 바꿔 주세요."],
     ["12/15(화) 20:00 통합 공지문을 확정해 주세요: LP 2년 잠금 링크 + 상위 6지갑 주소·용도 + 판매 잠금 일정 + 12/16~18 공개 바이백 $1만 일정.",
      "공지에는 사실만 씁니다. ‘같이 사자’, ‘몇 배 간다’, ‘수익 보장’ 같은 말은 0개여야 합니다.",
      "모든 공식 채널 상단에 진짜 컨트랙트 0x9e2A6BC92Da5a3b073C753C31a18e4fbAC09a471 고정 + ‘이 주소 외에는 가짜’ 안내.",
      "DexScreener($299)·DEXTools($195) 정보 등록 자료(로고·소개·웹·텔레그램·X·잠금 링크)를 미리 준비해 주세요.",
      "회원 보상은 바로 팔 수 있는 코인 지급을 멈추고 ‘90일 나눠 풀기’ 방식으로 바꾸는 안내문을 준비해 주세요."]),
    ("2026-12-16", "공개 바이백 1차 (12/16~12/18)",
     ["팀 15억·시드 10억·전략 5억 STAMPY를 판매 잠금(베스팅) 계약으로 옮겨 주세요. 잠금 확인 링크 공유.",
      "바이백 봇: 하루 $3,333 × 24조각(약 $139), 30~90분 무작위 간격, 미끄러짐 1%, 앞치기 차단 통로만 사용. 가격 목표 없이 일정대로.",
      "산 STAMPY는 즉시 0x000000000000000000000000000000000000dEaD 로 소각하고 tx 해시를 기록해 주세요.",
      "봇 지갑에는 하루치 자금만 두고, 개인키는 사람이 보관합니다."],
     ["매일 21:00 바이백 결과(산 양·평균가·소각 tx 링크)를 공지해 주세요.",
      "DexScreener·DEXTools·CoinGecko·CMC 신청을 이번 주 안에 접수해 주세요.",
      "루머 대응 문구: ‘잠금 링크·소각 링크로 확인하세요’ 한 줄 + 링크. 논쟁하지 않습니다.",
      "회원 보상 90일 분할 해제 전환 공지 일정을 확정해 주세요."]),
    ("2026-12-21", "1차 유동성·간판 (12/21~12/31)",
     ["12/28 1차 유동성: USDT $50,000 + STAMPY 3,809만 개를 $0.0018~$0.0050 집중구간에 넣고 포지션 NFT는 Safe로.",
      "물통 옮기기 봇(제안 모드) 연결: 범위 경계 15% 접근 시 Safe 트랜잭션 제안, 2명 서명.",
      "BscScan 토큰 정보 업데이트·Trust Wallet 로고 PR을 제출해 주세요.",
      "패밀리월렛 도장 결제에 STAMPY 결제 흐름을 테스트넷에서 끝내 주세요."],
     ["DexScreener·DEXTools 프로필이 뜨는지 확인하고 캡처를 공유해 주세요.",
      "12/31 연말 투명성 보고서(잠금·판매 잠금·소각·물통 깊이)를 게시해 주세요.",
      "팬케익스왑 농장(팜) 신청서를 제출해 주세요.",
      "1월 홍보자(KOL) 3~5명 후보와 ‘광고’ 표시 조건 계약서를 준비해 주세요."]),
    ("2027-01-01", "알리기 (2027-01)",
     ["묶어두기 보상(스테이킹) 계약: 보상 90일 분할 해제, 다계정 필터.",
      "1/20 2차 유동성 USDT $90,000 집중구간 배치 준비.",
      "톤티비(TonTV)·SceneDeal STAMPY 결제 10% 할인 API를 준비해 주세요."],
     ["1/8 미션 이벤트(무료 참여 가능, 다계정 필터, 보상 30일 잠금) 오픈.",
      "1/11~1/17 인기 순위 주간: DexScreener 부스트 + DEXTools 광고 + KOL 3~5명을 한 주에 몰아서.",
      "광고는 잠금·판매 잠금·정보등록 3개 링크가 모두 공개된 뒤에만 씁니다."]),
    ("2027-02-01", "쓸모·거래소 (2027-02~05)",
     ["TonTV·SceneDeal 결제·멤버십 연동 출시.", "매달 1일 공개 소각 자동 리포트(결제 수익 40%) 생성."],
     ["매달 1일 소각 영수증 공지.", "중형 거래소 협의 자료: 물통 $25만+, 하루 실거래 $3만~5만, 홀더 5,000명+ 달성 근거."]),
]


def phase_for(today):
    cur = PHASES[0]
    for ph in PHASES:
        if today >= ph[0]:
            cur = ph
    return cur


def analyze(dex, chain, mk, prev):
    price = chain["price_onchain"] if chain else dex["price"]
    pp = (prev or {}).get("snapshot", {})
    d_price = pct(price, pp.get("price"))
    d_pool = (chain["pool_usdt"] - pp["pool_usdt"]) if (chain and pp.get("pool_usdt")) else None
    wal = wallet_items(chain, (prev or {}).get("snapshot"), price) if chain else []
    whale_sell = sum(-w["d_usd"] for w in wal if w["kind"] == "whale" and w["d_usd"] < 0)
    top_move = any(abs(w["d_stampy"]) >= 1 for w in wal if w["kind"] in ("top6",))
    pool_drop = (d_pool is not None and pp.get("pool_usdt") and d_pool / pp["pool_usdt"] <= -0.2)
    c24 = dex.get("chg_h24") or 0
    bnb = mk["BNB"]["chg24"] if mk else 0
    buys, sells = dex.get("buys_h24") or 0, dex.get("sells_h24") or 0
    reasons = []
    if (d_price is not None and d_price <= -5) or pool_drop or whale_sell >= 1000 or top_move:
        grade = "경보"
        if d_price is not None and d_price <= -5: reasons.append("30분 가격 %.1f%%" % d_price)
        if pool_drop: reasons.append("물통 USDT 20% 이상 감소(유동성 제거 의심)")
        if whale_sell >= 1000: reasons.append("고래 매도 약 $%s" % format(round(whale_sell), ","))
        if top_move: reasons.append("상위 6지갑 이동")
    elif c24 <= -5 or bnb <= -5 or whale_sell >= 300 or (sells > max(2, buys * 2)):
        grade = "주의"
        if c24 <= -5: reasons.append("24시간 %.1f%%" % c24)
        if bnb <= -5: reasons.append("BNB 24시간 %.1f%%" % bnb)
        if whale_sell >= 300: reasons.append("고래 매도 약 $%s" % format(round(whale_sell), ","))
        if sells > max(2, buys * 2): reasons.append("매도 건수가 매수의 2배 이상")
    elif c24 >= 3 and buys >= sells and whale_sell < 100:
        grade = "좋음"; reasons.append("24시간 +%.1f%%, 매수 우위" % c24)
    else:
        grade = "보통"; reasons.append("큰 이상 없음")
    dp = depth(chain) if chain else {}
    s10 = dp.get("sell10k_now")
    brief = {"경보": "지금은 방어 모드입니다. 사실 확인 → 30분 안 공지 → 일정대로만 대응합니다.",
             "주의": "흔들릴 수 있는 구간입니다. 큰 주문·광고는 멈추고 감시를 2배로 합니다.",
             "좋음": "분위기가 좋습니다. 추격 매수는 하지 않고, 이 힘을 잠금·간판 공개로 굳힙니다.",
             "보통": "평소 흐름입니다. 이번 주 실행표(잠금·감시·공지)대로 갑니다."}[grade]
    headline = "%s · 가격 $%.7f · 물통 USDT $%s · $1만 매도 시 %s" % (
        grade, price, format(round(chain["pool_usdt"]) if chain else 0, ","),
        ("%.1f%%" % s10) if s10 is not None else "—")
    plans = make_plans(grade, price, chain, dp, mk, whale_sell)
    return {"grade": grade, "reasons": reasons, "brief": brief, "headline": headline,
            "delta_30m": {"price_pct": d_price, "pool_usdt": d_pool, "whale_sell_usd": whale_sell},
            "depth": dp, "wallets": wal, "plans": plans}


def make_plans(grade, price, chain, dp, mk, whale_sell):
    s_now = dp.get("sell10k_now"); s50 = dp.get("sell10k_v3_50k"); s140 = dp.get("sell10k_v3_140k")
    f = lambda v: ("%.1f%%" % v) if v is not None else "—"
    if grade == "경보":
        A = {"title": "플랜 A · 30분 사실 공지", "what": "감시봇 경보 내용(누가·얼마·어디로)을 확인하고 사실만 공지", "how_much": "$0",
             "by": "경보 후 30분 안", "effect": "루머보다 사실이 먼저 퍼져 따라 파는 공포를 줄입니다."}
        B = {"title": "플랜 B · 받침대 점검", "what": "$0.0021~$0.0024 USDT 매수벽 포지션이 살아 있는지 확인, 비었으면 같은 금액으로 다시 깔기", "how_much": "$2,800",
             "by": "오늘 안", "effect": "추가 투매가 와도 그 구간에서 풀 공식이 자동으로 받아 줍니다."}
        C = {"title": "플랜 C · 1차 집중 유동성 앞당기기", "what": "12/28 예정 USDT $5만 집중구간($0.0018~$0.005)을 앞당겨 배치", "how_much": "$50,000",
             "by": "48시간 안", "effect": "$1만 매도 충격 %s → %s." % (f(s_now), f(s50))}
    else:
        A = {"title": "플랜 A · 자물쇠 먼저", "what": "LP NFT #7817341 UNCX 2년 잠금 + 상위 6지갑 주소·판매 잠금 일정 공지", "how_much": "$110 (0.25 BNB)",
             "by": "2026-12-15 20:00", "effect": "‘먹튀’ 루머의 근거가 사라지고 외부 매수자가 들어올 문이 열립니다."}
        B = {"title": "플랜 B · 가격 근처 물통 집중 $5만", "what": "USDT $5만 + STAMPY 3,809만 개를 $0.0018~$0.005 구간에 (Safe 보관)", "how_much": "$50,000",
             "by": "2026-12-28", "effect": "$1만 매도 충격 %s → %s (방어력 약 2.6배 이상)." % (f(s_now), f(s50))}
        C = {"title": "플랜 C · 풀 패키지 $14만 + 알리기", "what": "1/20 2차 USDT $9만 추가 + 1월 인기 순위 주간 홍보 $4,500", "how_much": "$140,000 + $4,500",
             "by": "2027-01-20", "effect": "$1만 매도 충격 %s → %s. 거래소 협의 체력의 바닥이 됩니다." % (f(s_now), f(s140))}
    if mk and mk["BNB"]["chg24"] <= -5:
        C["note"] = "BNB가 24시간 %.1f%% 빠졌습니다. 홍보 집행은 BNB가 안정될 때까지 미룹니다." % mk["BNB"]["chg24"]
    return [A, B, C]


def directives(today, grade, analysis):
    name, dev, ops = phase_for(today)[1:]
    dev, ops = list(dev), list(ops)
    if grade in ("경보", "주의"):
        dev.insert(0, "[긴급] 감시봇 경보 원인(지갑·금액·tx)을 30분 안에 MM팀장에게 보내 주세요. 대응 거래는 앞치기 차단 통로로만.")
        ops.insert(0, "[긴급] 사실 확인 전에는 아무 말도 올리지 말고, 확인되면 30분 안에 사실만 공지해 주세요. 가격 약속·‘지금 사세요’ 금지.")
    stamp = now_local().strftime("%m/%d %H:%M")
    def msg(team, items):
        lines = ["[STAMPY MM팀장 → %s] %s (UTC+7) 지시" % (team, stamp),
                 "현재 판단: %s — %s" % (grade, analysis["brief"]), "단계: " + name, ""]
        lines += ["%d) %s" % (i + 1, t) for i, t in enumerate(items)]
        lines += ["", "원칙: 가짜 거래 0 · 잠금 먼저 · 사실만 공지 · 큰 주문은 잘게 + 앞치기 차단 통로."]
        return "\n".join(lines)
    return ({"phase": name, "items": dev, "copy_text": msg("스탬피·패밀리월렛 개발팀", dev)},
            {"phase": name, "items": ops, "copy_text": msg("스탬피·패밀리월렛 운영팀", ops)})


def main():
    prev = None
    if os.path.exists(OUT):
        try:
            prev = json.load(open(OUT, encoding="utf-8"))
        except Exception:
            prev = None
    errors, sources = [], {}
    dex = chain = mk = None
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
    if prev:  # carry forward the last good value of any failed collector
        ps = prev.get("snapshot", {})
        dex = dex or ps.get("dex"); mk = mk or ps.get("market")
        if chain is None and ps.get("pool_usdt"):
            chain = {"block": ps.get("block"), "pool_usdt": ps["pool_usdt"], "pool_stampy": ps["pool_stampy"],
                     "price_onchain": ps["price"], "liquidity_L": ps.get("liquidity_L"), "wallets": ps.get("wallets", {})}
    if not dex or not chain:
        print("collect failed:", errors, file=sys.stderr); sys.exit(1)
    an = analyze(dex, chain, mk, prev)
    t = now_local()
    dev, ops = directives(t.strftime("%Y-%m-%d"), an["grade"], an)
    snapshot = {"price": chain["price_onchain"], "price_dex": dex["price"], "pool_usdt": chain["pool_usdt"],
                "pool_stampy": chain["pool_stampy"], "liquidity_L": chain["liquidity_L"], "block": chain["block"],
                "dex": dex, "market": mk, "wallets": chain["wallets"]}
    hist = list((prev or {}).get("history", []))
    hist.append({"t": t.strftime("%Y-%m-%d %H:%M"), "price": round(chain["price_onchain"], 8),
                 "pool_usdt": round(chain["pool_usdt"], 2), "vol24": dex.get("vol_h24"),
                 "bnb24": round(mk["BNB"]["chg24"], 2) if mk else None, "grade": an["grade"],
                 "summary": an["headline"]})
    hist = hist[-48:]
    feed = {
        "schema": 1,
        "updated_at": t.strftime("%Y-%m-%d %H:%M:%S"), "timezone": "Asia/Saigon (UTC+7)",
        "updated_at_iso": t.isoformat(timespec="seconds"),
        "next_update_hint_min": 30,
        "pair": PAIR, "token": STAMPY,
        "sources": sources, "errors": errors,
        "snapshot": snapshot,
        "status": {"grade": an["grade"], "reasons": an["reasons"], "brief": an["brief"], "headline": an["headline"],
                   "delta_30m": an["delta_30m"], "depth": an["depth"]},
        "market_impact": market_items(mk) if mk else [],
        "wallet_watch": an["wallets"],
        "plans": an["plans"],
        "dev_directives": dev, "ops_directives": ops,
        "history": hist,
        "disclaimer": "공개 온체인·시장 데이터 기반 MM 운영 메모입니다. 투자 권유·가격 보장이 아니며, 자전거래·매수 담합을 권하지 않습니다.",
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(feed, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, OUT)
    print("ok", feed["updated_at"], an["headline"], "errors=%d" % len(errors))


if __name__ == "__main__":
    main()
