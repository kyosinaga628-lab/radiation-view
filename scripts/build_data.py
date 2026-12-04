"""Build map data from EMDB item 449 (環境放射能水準調査 モニタリングポスト, daily 9-10時値).

Usage:
  python scripts/build_data.py                # download from EMDB, write docs/data/
  python scripts/build_data.py --zips DIR     # use already-downloaded 449_*.zip files

Source: 放射性物質モニタリングデータの情報公開サイト (原子力規制委員会)
        https://radioactivity.nra.go.jp/emdb/download  (item_code 449)
Outputs (docs/data/):
  stations.json  station meta + normal-range stats + latest value
  series.json    daily values (nSv/h integers, null = missing) from START
  meta.json      build info and source
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import http.cookiejar
import io
import json
import pathlib
import statistics
import time
import urllib.request
import zipfile

ITEM = 449
FIRST_FY = 2019
BASE = "https://radioactivity.nra.go.jp/emdb/download"
UA = "Mozilla/5.0 (compatible; radiation-view/0.1; +https://github.com/kyosinaga628-lab/radiation-view)"
MP_NOTE = "9-10時のモニタリングポストの測定値"
OUT = pathlib.Path("docs/data")

PREF_ORDER = [
    "北海道", "青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県", "茨城県", "栃木県", "群馬県",
    "埼玉県", "千葉県", "東京都", "神奈川県", "新潟県", "富山県", "石川県", "福井県", "山梨県", "長野県",
    "岐阜県", "静岡県", "愛知県", "三重県", "滋賀県", "京都府", "大阪府", "兵庫県", "奈良県", "和歌山県",
    "鳥取県", "島根県", "岡山県", "広島県", "山口県", "徳島県", "香川県", "愛媛県", "高知県", "福岡県",
    "佐賀県", "長崎県", "熊本県", "大分県", "宮崎県", "鹿児島県", "沖縄県",
]


def download_zips() -> dict[int, bytes]:
    cj = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    h = {"User-Agent": UA, "Accept-Language": "ja,en;q=0.8", "Referer": BASE}
    op.open(urllib.request.Request(BASE, headers=h), timeout=60).read()
    out = {}
    this_fy = dt.date.today().year if dt.date.today().month >= 4 else dt.date.today().year - 1
    for fy in range(FIRST_FY, this_fy + 2):
        url = f"{BASE}/zip/{ITEM}/{fy}/1/0"  # char=1 (UTF-8), lang=0 (ja)
        try:
            b = op.open(urllib.request.Request(url, headers=h), timeout=180).read()
        except Exception as e:  # noqa: BLE001
            print(f"FY{fy}: skip ({e})")
            continue
        if b[:2] == b"PK":
            out[fy] = b
            print(f"FY{fy}: {len(b):,} bytes")
        time.sleep(1)
    return out


def load_zips_dir(d: pathlib.Path) -> dict[int, bytes]:
    out = {}
    for p in sorted(d.glob("449_*.zip")):
        out[int(p.stem.split("_")[1])] = p.read_bytes()
    return out


def parse_date(s: str) -> dt.date:
    y, m, d = (int(x) for x in s.strip().split("/"))
    return dt.date(y, m, d)


def rows_from_zip(b: bytes):
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        for name in z.namelist():
            if name.lower().endswith(".csv"):
                text = z.read(name).decode("utf-8-sig")
                yield from csv.DictReader(io.StringIO(text))


def km(a, b):
    import math
    dy = (a["lat"] - b["lat"]) * 111.0
    dx = (a["lon"] - b["lon"]) * 111.0 * math.cos(math.radians(a["lat"]))
    return math.hypot(dx, dy)


def pct(sorted_vals, q):
    if not sorted_vals:
        return None
    k = (len(sorted_vals) - 1) * q
    f = int(k)
    c = min(f + 1, len(sorted_vals) - 1)
    return sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zips", type=pathlib.Path)
    a = ap.parse_args()
    zips = load_zips_dir(a.zips) if a.zips else download_zips()
    if not zips:
        raise SystemExit("no data")

    # key = prefecture (one 水準調査 MP per prefecture); keep latest metadata
    meta: dict[str, dict] = {}
    vals: dict[str, dict[dt.date, float]] = {}
    for fy in sorted(zips):
        for r in rows_from_zip(zips[fy]):
            # 「…測定値。1ｍ高さの値（推計）については調整中。」のような追記つきの行も含める
            if not r.get("備考", "").strip().startswith(MP_NOTE) or r.get("単位", "").strip() != "μSv/h":
                continue
            try:
                v = float(r["値"])
                d = parse_date(r["試料採取開始日"])
            except (ValueError, KeyError):
                continue
            pref = r["都道府県"].strip()
            m = {
                "id": f"P{PREF_ORDER.index(pref) + 1:02d}" if pref in PREF_ORDER else pref,
                "pref": pref,
                "city": r["市町村"].strip(),
                "name": r["測定地点番号など"].replace(r["市町村"].strip(), "", 1).strip(),
                "lat": round(float(r["緯度"]), 5),
                "lon": round(float(r["経度"]), 5),
                "height_m": round(float(r["採取深度上端または測定の高さ(cm)"]) / 100, 2)
                if r["採取深度上端または測定の高さ(cm)"].strip() else None,
                "d1f_km": float(r["福島第一原発からの距離(km)"]) if r["福島第一原発からの距離(km)"].strip() else None,
            }
            prev = meta.get(pref)
            if prev is None or d >= prev["_last"]:
                if prev and km(prev, m) > 0.5:  # relocation (ignore coordinate fixes)
                    m["moved_from"] = {"lat": prev["lat"], "lon": prev["lon"], "until": prev["_last"].isoformat()}
                elif prev and "moved_from" in prev:
                    m["moved_from"] = prev["moved_from"]
                m["_last"] = d
                meta[pref] = m
            vals.setdefault(pref, {})[d] = v

    all_dates = sorted({d for s in vals.values() for d in s})
    start, end = all_dates[0], all_dates[-1]
    ndays = (end - start).days + 1
    stations, series = [], {}
    for pref in sorted(meta, key=lambda p: PREF_ORDER.index(p) if p in PREF_ORDER else 99):
        m = meta[pref]
        s = vals[pref]
        arr = [None] * ndays
        for d, v in s.items():
            arr[(d - start).days] = round(v * 1000)  # nSv/h
        series[m["id"]] = arr
        # normal range: last 3 years of data at the current location
        since = m["_last"] - dt.timedelta(days=365 * 3)
        if "moved_from" in m:
            since = max(since, dt.date.fromisoformat(m["moved_from"]["until"]) + dt.timedelta(days=1))
        recent = sorted(v for d, v in s.items() if d >= since)
        last_d = max(s)
        st = {k: v for k, v in m.items() if not k.startswith("_")}
        st.update({
            "n": len(recent),
            "p01": round(pct(recent, 0.01), 3), "p05": round(pct(recent, 0.05), 3),
            "p50": round(statistics.median(recent), 3),
            "p95": round(pct(recent, 0.95), 3), "p99": round(pct(recent, 0.99), 3),
            "min": min(recent), "max": max(recent),
            "latest": {"date": last_d.isoformat(), "value": s[last_d]},
        })
        stations.append(st)

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "stations.json").write_text(json.dumps(stations, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (OUT / "series.json").write_text(json.dumps({"start": start.isoformat(), "unit": "nSv/h", "values": series},
                                                separators=(",", ":")), encoding="utf-8")
    (OUT / "meta.json").write_text(json.dumps({
        "built_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "data_start": start.isoformat(), "data_end": end.isoformat(),
        "stations": len(stations),
        "source": "放射性物質モニタリングデータの情報公開サイト（原子力規制委員会）環境放射能水準調査の実施結果（モニタリングポスト）",
        "source_url": "https://radioactivity.nra.go.jp/emdb/",
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"stations={len(stations)} days={ndays} {start}..{end}")


if __name__ == "__main__":
    main()
