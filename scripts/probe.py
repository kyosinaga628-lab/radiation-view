"""Probe data sources from GitHub Actions (round 2).

- Retries ENVRADDB with a DNS check (round 1: name resolution failed).
- Fetches RAMIS (Next.js SPA) JS chunks and extracts API-like endpoints.
- Explores the NRA monitoring portal (radioactivity.nra.go.jp/emdb) and
  the MOE CSV host (housyasen.env.go.jp).
Writes probe/report.md and raw heads under probe/raw/. Stdlib only.
"""
from __future__ import annotations

import datetime as dt
import pathlib
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

OUT = pathlib.Path("probe")
RAW = OUT / "raw"
UA = "Mozilla/5.0 (compatible; radiation-view-probe/0.2; +https://github.com/kyosinaga628-lab/radiation-view)"

DNS_HOSTS = [
    "www.kankyo-hoshano.go.jp",
    "kankyo-hoshano.go.jp",
    "www.ramis.nra.go.jp",
    "radioactivity.nra.go.jp",
    "housyasen.env.go.jp",
]
SEEDS = [
    "https://www.kankyo-hoshano.go.jp/data/database/",
    "https://radioactivity.nra.go.jp/emdb/utilization",
    "https://radioactivity.nra.go.jp/emdb/",
    "https://radioactivity.nra.go.jp/ja/",
    "https://housyasen.env.go.jp/",
]
SPA = "https://www.ramis.nra.go.jp/"
KEYWORDS = re.compile(
    r"(csv|download|dl|api|json|data|monitor|search|空間線量|線量率|ダウンロード|データ|利用|規約|terms|opendata)",
    re.I,
)
ENDPOINT_RE = re.compile(
    r"""["'`]((?:https?://[^"'`\s]+)|(?:/[A-Za-z0-9_\-./]*(?:api|json|csv|data|download|station|monitor|dose)[A-Za-z0-9_\-./?=&{}$]*))["'`]""",
    re.I,
)
MAX_FOLLOW = 30
HEAD_BYTES = 4000


def fetch(url: str, limit: int = 3_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ja,en;q=0.8"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return {"url": url, "final_url": r.geturl(), "status": r.status,
                    "ctype": r.headers.get("Content-Type", ""), "body": r.read(limit)}
    except urllib.error.HTTPError as e:
        return {"url": url, "final_url": url, "status": e.code, "ctype": "", "body": b"", "error": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"url": url, "final_url": url, "status": None, "ctype": "", "body": b"", "error": repr(e)}


def decode(body: bytes) -> str:
    for enc in ("utf-8", "cp932", "euc-jp"):
        try:
            return body.decode(enc)
        except UnicodeDecodeError:
            continue
    return body.decode("utf-8", "replace")


def slug(url: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", url)[:150]


def save_head(u, c):
    if c["body"]:
        (RAW / (slug(u) + ".txt")).write_text(
            f"URL: {u}\nFINAL: {c['final_url']}\nTYPE: {c['ctype']}\n\n{decode(c['body'][:HEAD_BYTES])}",
            encoding="utf-8")


def links(html: str, base: str):
    out = []
    for m in re.finditer(r'<a\b[^>]*href=["\']([^"\'#]+)["\'][^>]*>(.*?)</a>', html, re.I | re.S):
        out.append((urllib.parse.urljoin(base, m.group(1).strip()),
                    re.sub(r"<[^>]+>|\s+", " ", m.group(2)).strip()[:80]))
    return out


def main():
    RAW.mkdir(parents=True, exist_ok=True)
    for f in RAW.glob("*"):
        f.unlink()
    L = [f"# Probe report (round 2)\n\nRun at {dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')} (UTC).\n"]

    L.append("\n## DNS\n\n")
    for h in DNS_HOSTS:
        try:
            ips = sorted({a[4][0] for a in socket.getaddrinfo(h, 443)})
            L.append(f"- {h}: {', '.join(ips)}\n")
        except Exception as e:  # noqa: BLE001
            L.append(f"- {h}: FAIL {e!r}\n")

    # --- SPA endpoint extraction
    L.append(f"\n## RAMIS SPA endpoints: {SPA}\n\n")
    r = fetch(SPA)
    html = decode(r["body"]) if r["body"] else ""
    chunks = sorted(set(re.findall(r'/_next/static/chunks/[A-Za-z0-9_\-]+\.js', html)))
    L.append(f"- chunks found: {len(chunks)}\n")
    endpoints: dict[str, set] = {}
    for ch in chunks:
        c = fetch(urllib.parse.urljoin(SPA, ch))
        js = decode(c["body"]) if c["body"] else ""
        for m in ENDPOINT_RE.finditer(js):
            s = m.group(1)
            if "_next/static" in s or s.endswith((".js", ".css", ".png", ".svg", ".woff2")):
                continue
            endpoints.setdefault(s, set()).add(ch.rsplit("/", 1)[-1])
    L.append(f"- endpoint-like strings: {len(endpoints)}\n\n")
    for s in sorted(endpoints)[:300]:
        L.append(f"  - `{s}`\n")
    (OUT / "ramis_endpoints.txt").write_text("\n".join(sorted(endpoints)), encoding="utf-8")

    # try plausible relative endpoints
    tried = 0
    L.append("\n### Trying relative endpoints\n\n| status | type | url |\n|---|---|---|\n")
    for s in sorted(endpoints):
        if tried >= MAX_FOLLOW or not s.startswith("/") or "{" in s or "$" in s:
            continue
        u = urllib.parse.urljoin(SPA, s)
        c = fetch(u, limit=300_000)
        tried += 1
        L.append(f"| {c['status']} | {c['ctype'][:40]} | {u} |\n")
        save_head(u, c)

    # --- crawl seeds
    for seed in SEEDS:
        L.append(f"\n## Seed: {seed}\n")
        r = fetch(seed)
        L.append(f"- status: {r['status']}  final: {r['final_url']}  type: {r['ctype']}  err: {r.get('error','')}\n")
        if not r["body"]:
            continue
        html = decode(r["body"])
        (RAW / (slug(seed) + ".html")).write_text(html, encoding="utf-8")
        t = re.search(r"<title>(.*?)</title>", html, re.I | re.S)
        L.append(f"- title: {t.group(1).strip() if t else ''}\n")
        seen, cands = set(), []
        for u, txt in links(html, r["final_url"]):
            if u in seen or not u.startswith("http"):
                continue
            seen.add(u)
            if KEYWORDS.search(u) or KEYWORDS.search(txt):
                cands.append((u, txt))
        L.append(f"- links: {len(seen)}, candidates: {len(cands)}\n\n| status | type | text | url |\n|---|---|---|---|\n")
        for u, txt in cands[:MAX_FOLLOW]:
            c = fetch(u, limit=300_000)
            L.append(f"| {c['status']} | {c['ctype'][:40]} | {txt.replace('|','/')} | {u} |\n")
            save_head(u, c)
        for u, txt in cands[MAX_FOLLOW:]:
            L.append(f"| - | not followed | {txt.replace('|','/')} | {u} |\n")

    (OUT / "report.md").write_text("".join(L), encoding="utf-8")
    print("".join(L))


if __name__ == "__main__":
    main()
