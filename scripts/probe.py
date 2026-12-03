"""Probe data sources (ENVRADDB / RAMIS) from GitHub Actions.

Fetches the top pages, collects links that look like data/download/API,
fetches a limited number of them, and writes a report to probe/report.md
plus raw heads under probe/raw/. No third-party dependencies.
"""
from __future__ import annotations

import datetime as dt
import pathlib
import re
import urllib.error
import urllib.parse
import urllib.request

OUT = pathlib.Path("probe")
RAW = OUT / "raw"
UA = "Mozilla/5.0 (compatible; jp-dose-map-probe/0.1; +https://github.com/kyosinaga628-lab)"

SEEDS = [
    "https://www.kankyo-hoshano.go.jp/",
    "https://www.kankyo-hoshano.go.jp/data/database/",
    "https://www.ramis.nra.go.jp/",
    "https://www.erms.nsr.go.jp/",
]
KEYWORDS = re.compile(
    r"(csv|download|dl|api|json|data|monitor|kukan|空間線量|線量率|ダウンロード|データ|利用|規約|terms)",
    re.I,
)
MAX_FOLLOW_PER_SEED = 25
HEAD_BYTES = 4000


def fetch(url: str, limit: int = 2_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ja,en;q=0.8"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read(limit)
            return {
                "url": url,
                "final_url": r.geturl(),
                "status": r.status,
                "ctype": r.headers.get("Content-Type", ""),
                "length": r.headers.get("Content-Length", ""),
                "body": body,
            }
    except urllib.error.HTTPError as e:
        return {"url": url, "final_url": url, "status": e.code, "ctype": "", "length": "", "body": b"", "error": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"url": url, "final_url": url, "status": None, "ctype": "", "length": "", "body": b"", "error": repr(e)}


def decode(body: bytes) -> str:
    for enc in ("utf-8", "cp932", "euc-jp"):
        try:
            return body.decode(enc)
        except UnicodeDecodeError:
            continue
    return body.decode("utf-8", "replace")


def links(html: str, base: str):
    out = []
    for m in re.finditer(r'<a\b[^>]*href=["\']([^"\'#]+)["\'][^>]*>(.*?)</a>', html, re.I | re.S):
        href, text = m.group(1).strip(), re.sub(r"<[^>]+>|\s+", " ", m.group(2)).strip()
        out.append((urllib.parse.urljoin(base, href), text[:80]))
    # also forms / scripts that hint at endpoints
    for m in re.finditer(r'(?:action|src)=["\']([^"\']+)["\']', html, re.I):
        out.append((urllib.parse.urljoin(base, m.group(1)), "[form/script]"))
    return out


def slug(url: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", url)[:150]


def main():
    RAW.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    lines = [f"# Probe report\n\nRun at {now} (UTC) from GitHub Actions.\n"]

    for seed in SEEDS:
        lines.append(f"\n## Seed: {seed}\n")
        r = fetch(seed)
        lines.append(f"- status: {r['status']}  final: {r['final_url']}  type: {r['ctype']}  err: {r.get('error','')}\n")
        if not r["body"]:
            continue
        html = decode(r["body"])
        (RAW / (slug(seed) + ".html")).write_text(html, encoding="utf-8")
        title = re.search(r"<title>(.*?)</title>", html, re.I | re.S)
        lines.append(f"- title: {title.group(1).strip() if title else ''}\n")

        seen, cands = set(), []
        for u, t in links(html, r["final_url"]):
            if u in seen or not u.startswith("http"):
                continue
            seen.add(u)
            if KEYWORDS.search(u) or KEYWORDS.search(t):
                cands.append((u, t))
        lines.append(f"- candidate links: {len(cands)} (following up to {MAX_FOLLOW_PER_SEED})\n")
        lines.append("\n| status | type | text | url |\n|---|---|---|---|\n")
        for u, t in cands[:MAX_FOLLOW_PER_SEED]:
            c = fetch(u, limit=200_000)
            lines.append(f"| {c['status']} | {c['ctype'][:40]} | {t.replace('|','/')} | {u} |\n")
            if c["body"]:
                head = decode(c["body"][:HEAD_BYTES])
                (RAW / (slug(u) + ".txt")).write_text(
                    f"URL: {u}\nFINAL: {c['final_url']}\nTYPE: {c['ctype']}\n\n{head}", encoding="utf-8"
                )
        if len(cands) > MAX_FOLLOW_PER_SEED:
            lines.append("\nNot followed:\n")
            for u, t in cands[MAX_FOLLOW_PER_SEED:]:
                lines.append(f"- {t} — {u}\n")

    (OUT / "report.md").write_text("".join(lines), encoding="utf-8")
    print("".join(lines))


if __name__ == "__main__":
    main()
