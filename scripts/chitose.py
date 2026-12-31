#!/usr/bin/env python3
"""新千歳空港（RJCC）の気象と着陸実績を集めて chitose.json を作る。標準ライブラリのみ。

使い方: python3 scripts/chitose.py 出力先.json [前回の.json]
環境変数 AEROAPI_KEY があれば着陸実績も取る（無ければ気象のみ）。
"""
import json, math, os, re, sys, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone

UTC, JST = timezone.utc, timezone(timedelta(hours=9))
RWY = 353            # 滑走路の真方位（OurAirports）
MONTHLY_CAP = 900    # AeroAPI の月間上限。1回0.005ドル x 900 = 4.5ドル
GAP_HOURS = range(8, 21)  # 着陸の途切れを判定する時間帯（JST）
WX = "https://aviationweather.gov/api/data/metar?ids=RJCC&format=json&taf=true&hours=6"
AERO = "https://aeroapi.flightaware.com/aeroapi/airports/RJCC/flights/arrivals?max_pages=1"


def iso(t): return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
def parse_iso(s): return datetime.fromisoformat(s.replace("Z", "+00:00"))


def get(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": "road-check (personal)", **(headers or {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"null")


WXRE = re.compile(r"^(\+|-|VC)?((?:MI|BC|PR|DR|BL|SH|TS|FZ|DZ|RA|SN|SG|PL|GR|GS|IC|UP|BR|FG|FU|HZ|DU|SA|SQ)+)$")


def elements(text):
    """METAR/TAF の一区切りから風・視程・雲・天気を拾う。書かれていない項目は入れない。"""
    e, wx = {}, []
    for t in text.split():
        if m := re.match(r"^(\d{3}|VRB)(\d{2,3})(?:G(\d{2,3}))?KT$", t):
            e["dir"] = None if m[1] == "VRB" else int(m[1])
            e["spd"], e["gust"] = int(m[2]), int(m[3]) if m[3] else None
        elif t == "CAVOK": e.update(vis=9999, ceil=None, wx=[])
        elif re.match(r"^\d{4}$", t): e["vis"] = int(t)
        elif m := re.match(r"^R\d\d[LCR]?/([PM])?(\d{4})", t):
            e["rvr"] = min(e.get("rvr", 9999), int(m[2]))
        elif m := re.match(r"^(BKN|OVC|VV)(\d{3})", t):
            c = int(m[2]) * 100
            e["ceil"] = c if e.get("ceil") is None else min(e["ceil"], c)
        elif re.match(r"^(FEW|SCT)\d{3}|^(NSC|SKC|CLR|NCD)$", t): e.setdefault("ceil", None)
        elif t == "NSW": e["wx"] = []
        elif WXRE.match(t): wx.append(t)
    if wx: e["wx"] = wx
    return e


def wx_ja(t):
    m = WXRE.match(t); it, b = m[1] or "", m[2]
    if "TS" in b: s = "雷" + ("雪" if "SN" in b else "雨" if "RA" in b else "")
    elif "BLSN" in b: s = "地吹雪"
    elif "DRSN" in b: s = "低い地吹雪"
    elif "FZRA" in b or "FZDZ" in b: s = "着氷性の雨"
    elif "FZFG" in b: s = "着氷性の霧"
    elif "SN" in b and "RA" in b: s = "みぞれ"
    elif "SN" in b or "SG" in b: s = "雪"
    elif "GS" in b or "GR" in b or "PL" in b: s = "あられ・ひょう"
    elif "RA" in b or "DZ" in b: s = "雨"
    elif "FG" in b: s = "霧"
    elif "BR" in b: s = "もや"
    else: s = b
    return {"+": "強い", "-": "弱い", "VC": "周辺で"}.get(it, "") + s


def crosswind(e):
    v = max(e.get("spd") or 0, e.get("gust") or 0)
    if e.get("dir") is None: return v
    return round(abs(math.sin(math.radians(e["dir"] - RWY))) * v)


def judge(e):
    """0=支障は少なめ 1=注意 2=乱れやすい 3=着陸が難しい条件。独自の目安。"""
    lv, why = 0, []
    def add(l, s):
        nonlocal lv
        lv = max(lv, l)
        if l: why.append((l, s))
    vis, rvr = e.get("vis"), e.get("rvr")
    if rvr is not None and rvr < 1600: add(3 if rvr < 550 else 2, f"滑走路視距離{rvr}m")
    elif vis is not None:
        l = 3 if vis < 550 else 2 if vis < 1600 else 1 if vis < 3200 else 0
        if rvr is not None: l = min(l, 1)
        add(l, f"視程{vis:,}m")
    c = e.get("ceil")
    if c is not None: add(3 if c < 200 else 2 if c < 500 else 1 if c < 1000 else 0, f"雲の高さ約{c:,}ft")
    for t in e.get("wx") or []:
        b = t.lstrip("+-")
        heavy = "FZRA" in b or "FZDZ" in b or "TS" in b or (t[0] == "+" and "SN" in b)
        add(2 if heavy else 1 if re.search("SN|SG|PL|GS|GR|FG", b) else 0, wx_ja(t))
    x = crosswind(e)
    add(3 if x >= 35 else 2 if x >= 25 else 1 if x >= 15 else 0, f"横風約{x}kt")
    why.sort(key=lambda w: -w[0])
    return lv, list(dict.fromkeys(s for _, s in why))


def near(day, hour, ref):
    """DDHH を ref に最も近い日時にする（月またぎ・24時に対応）。"""
    best = None
    for k in range(-3, 4):
        d = (ref + timedelta(days=k)).replace(hour=0, minute=0, second=0, microsecond=0)
        if d.day == day: best = d
    if best is None: raise ValueError("TAFの日付が解釈できません")
    return best + timedelta(hours=hour)


def parse_metar(raw, obs):
    body = re.split(r"\s(?:RMK|BECMG|TEMPO|NOSIG)\b", raw)[0]
    body = re.sub(r"^(?:METAR |SPECI )?(?:COR )?RJCC \d{6}Z\s*(?:AUTO |COR )?", "", body)
    e = elements(body)
    lv, why = judge(e)
    return {"raw": raw, "time": iso(obs), "level": lv, "why": why, "vis": e.get("vis"), "rvr": e.get("rvr"),
            "ceil": e.get("ceil"), "dir": e.get("dir"), "spd": e.get("spd"), "gust": e.get("gust"),
            "cross": crosswind(e), "wx": [wx_ja(t) for t in e.get("wx") or []]}


def parse_taf(raw, now):
    """1時間ごとに、基本の予報と一時的な予報のうち悪いほうを採る。"""
    m = re.search(r"\b(\d{2})(\d{2})/(\d{2})(\d{2})\b(.*)", raw, re.S)
    if not m: return []
    start, end = near(int(m[1]), int(m[2]), now), near(int(m[3]), int(m[4]), now)
    parts = re.split(r"\s(?=(?:PROB\d\d TEMPO|PROB\d\d|TEMPO|BECMG|FM\d{6})\b)", " " + m[5].strip())
    changes = []
    for p in parts[1:]:
        if f := re.match(r"FM(\d\d)(\d\d)\d\d", p):
            changes.append(("FM", near(int(f[1]), int(f[2]), now), None, elements(p)))
        elif q := re.search(r"(\d\d)(\d\d)/(\d\d)(\d\d)", p):
            kind = "BECMG" if p.startswith("BECMG") else "TEMPO"
            changes.append((kind, near(int(q[1]), int(q[2]), now), near(int(q[3]), int(q[4]), now),
                            elements(p[q.end():])))
    out, t = [], max(start, now.replace(minute=0, second=0, microsecond=0))
    while t < end:
        states = [elements(parts[0])]
        for kind, a, b, e in changes:
            if kind == "FM" and t >= a: states = [e]
            elif kind == "BECMG" and t >= b: states = [{**s, **e} for s in states]
            elif kind == "BECMG" and t >= a: states += [{**s, **e} for s in states]
        temp = [{**s, **e} for kind, a, b, e in changes if kind == "TEMPO" and a <= t < b for s in states]
        base = max((judge(s) for s in states), key=lambda j: j[0])
        worst = max([base] + [judge(s) for s in temp], key=lambda j: j[0])
        out.append({"t": iso(t), "level": worst[0], "why": worst[1], "temp": worst[0] > base[0]})
        t += timedelta(hours=1)
    return out


def landings(flights, now):
    on = sorted((parse_iso(f["actual_on"]) for f in flights if f.get("actual_on")), reverse=True)
    on = [t for t in on if t <= now + timedelta(minutes=2)]
    if not on: return None
    r = {"fetched": iso(now), "last": iso(on[0]), "gap": max(0, round((now - on[0]).total_seconds() / 60)),
         "n60": sum(now - t <= timedelta(hours=1) for t in on), "level": 0}
    r["capped"] = r["n60"] == len(on) >= 15  # 1ページ分がすべて1時間以内＝実際はもっと多い
    r["judged"] = now.astimezone(JST).hour in GAP_HOURS
    if r["judged"]: r["level"] = 3 if r["gap"] >= 60 else 2 if r["gap"] >= 30 else 0
    return r


def aero_due(prev, now, wx_level):
    """無料枠を守る。7〜22時のみ、荒天時は毎回、平穏時は約1時間おき。"""
    use = (prev or {}).get("usage") or {}
    month = now.strftime("%Y-%m")
    n = use.get("n", 0) if use.get("month") == month else 0
    if n >= MONTHLY_CAP: return n, "今月の取得上限に達しました"
    if not 7 <= now.astimezone(JST).hour < 22: return n, "夜間は取得しません（7〜22時のみ）"
    last = use.get("last")
    if wx_level == 0 and last and now - parse_iso(last) < timedelta(minutes=50): return n, "wait"
    return n, None


def main(out, prev_path=None):
    now = datetime.now(UTC)
    prev = None
    if prev_path and os.path.exists(prev_path):
        with open(prev_path) as f: prev = json.load(f)
    d = {"fetched": iso(now), "errors": []}
    try:
        rows = sorted(get(WX) or [], key=lambda r: -r["obsTime"])
        if not rows: raise ValueError("観測がありません")
        obs = [parse_metar(r["rawOb"], datetime.fromtimestamp(r["obsTime"], UTC)) for r in rows]
        d["now"], d["history"] = obs[0], [{k: o[k] for k in ("time", "level", "why")} for o in obs[1:7]]
        taf = rows[0].get("rawTaf") or ""
        d["taf"] = {"raw": taf, "hours": parse_taf(taf, now)}
    except Exception as x:
        d["errors"].append(f"気象の取得に失敗（{type(x).__name__}）")
        for k in ("now", "history", "taf"):
            if prev and prev.get(k): d[k] = prev[k]

    key = os.environ.get("AEROAPI_KEY", "").strip()
    d["usage"] = (prev or {}).get("usage")
    old = (prev or {}).get("landings")
    if not key: d["landings"], d["landings_note"] = None, "未設定"
    else:
        n, skip = aero_due(prev, now, d.get("now", {}).get("level", 1))
        if skip:
            d["landings"] = old
            if skip != "wait": d["landings_note"] = skip
        else:
            d["usage"] = {"month": now.strftime("%Y-%m"), "n": n + 1, "last": iso(now)}
            try: d["landings"] = landings(get(AERO, {"x-apikey": key}).get("arrivals", []), now)
            except Exception as x:
                code = f" {x.code}" if isinstance(x, urllib.error.HTTPError) else ""
                d["landings"] = old
                d["errors"].append(f"着陸実績の取得に失敗（{type(x).__name__}{code}）")
    with open(out, "w") as f: json.dump(d, f, ensure_ascii=False, indent=1)
    print(json.dumps({k: d.get(k) for k in ("fetched", "errors", "usage", "landings_note")}, ensure_ascii=False))


if __name__ == "__main__": main(*sys.argv[1:3])
