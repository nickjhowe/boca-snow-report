#!/usr/bin/env python3
"""Weekly bocaskiclub.com website report from Google Analytics 4.

Reads:
  GA_SERVICE_ACCOUNT_B64  base64 of the service account JSON key
                          (GA_SERVICE_ACCOUNT_JSON with the raw JSON also works)
  GA_PROPERTY_ID          numeric GA4 property id

Writes an HTML email body (and a short plain-text summary) for the most recent
complete Monday-Sunday week, compared with the week before and the 4-week
average before that.

Usage:
  python3 weekly_report.py --out report.html [--summary summary.txt]
  python3 weekly_report.py --sample --out preview.html   # layout preview, fake data
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

API = "https://analyticsdata.googleapis.com/v1beta"
SCOPE = "https://www.googleapis.com/auth/analytics.readonly"
SITE = "https://bocaskiclub.com"

# Pages the board cares about by name (path -> label).
KEY_PAGES = {
    "/join": "Join page",
    "/trips": "Trips page",
    "/snow-report": "Snow Report",
    "/events": "Social Events",
    "/ski-trips-from-south-florida": "How It Works",
}


# ---------------------------------------------------------------- auth / API

def load_key() -> dict:
    raw = os.environ.get("GA_SERVICE_ACCOUNT_B64")
    if raw:
        raw = raw.strip().strip('"').strip("'")
        return json.loads(base64.b64decode(raw))
    raw = os.environ.get("GA_SERVICE_ACCOUNT_JSON")
    if raw:
        return json.loads(raw)
    sys.exit("Missing GA_SERVICE_ACCOUNT_B64 (or GA_SERVICE_ACCOUNT_JSON).")


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def access_token(key: dict) -> str:
    now = int(time.time())
    header = {"alg": "RS256", "typ": "JWT", "kid": key.get("private_key_id", "")}
    claims = {
        "iss": key["client_email"],
        "scope": SCOPE,
        "aud": key.get("token_uri", "https://oauth2.googleapis.com/token"),
        "iat": now,
        "exp": now + 3600,
    }
    signing_input = f"{b64url(json.dumps(header).encode())}.{b64url(json.dumps(claims).encode())}"
    pk = serialization.load_pem_private_key(key["private_key"].encode(), password=None)
    sig = pk.sign(signing_input.encode(), padding.PKCS1v15(), hashes.SHA256())
    body = urllib.parse.urlencode({
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "assertion": f"{signing_input}.{b64url(sig)}",
    }).encode()
    req = urllib.request.Request(claims["aud"], data=body)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)["access_token"]


def batch_run(token: str, prop: str, requests: list[dict]) -> list[dict]:
    req = urllib.request.Request(
        f"{API}/properties/{prop}:batchRunReports",
        data=json.dumps({"requests": requests}).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)["reports"]
    except urllib.error.HTTPError as e:
        sys.exit(f"GA API error {e.code}: {e.read().decode()[:800]}")


def rows(report: dict) -> list[dict]:
    """Flatten a GA report into dicts keyed by dimension/metric names."""
    dn = [d["name"] for d in report.get("dimensionHeaders", [])]
    mn = [m["name"] for m in report.get("metricHeaders", [])]
    out = []
    for r in report.get("rows", []):
        row = {n: v["value"] for n, v in zip(dn, r.get("dimensionValues", []))}
        for n, v in zip(mn, r.get("metricValues", [])):
            row[n] = float(v["value"])
        out.append(row)
    return out


# ---------------------------------------------------------------- dates

def weeks(today: dt.date):
    """Last complete Mon-Sun week, the week before, and the 4 weeks before this one."""
    this_mon = today - dt.timedelta(days=today.weekday())
    start = this_mon - dt.timedelta(days=7)
    end = start + dt.timedelta(days=6)
    prev_start = start - dt.timedelta(days=7)
    prev_end = start - dt.timedelta(days=1)
    avg_start = start - dt.timedelta(days=28)
    return start, end, prev_start, prev_end, avg_start


def dr(a: dt.date, b: dt.date, name: str) -> dict:
    return {"startDate": a.isoformat(), "endDate": b.isoformat(), "name": name}


# ---------------------------------------------------------------- fetch

def fetch(today: dt.date) -> dict:
    prop = os.environ.get("GA_PROPERTY_ID", "336304183").strip().strip('"')  # bocaskiclub.com GA4
    if not prop:
        sys.exit("Missing GA_PROPERTY_ID.")
    token = access_token(load_key())
    start, end, prev_start, prev_end, avg_start = weeks(today)
    cur, prev = dr(start, end, "cur"), dr(prev_start, prev_end, "prev")

    week_metrics = [{"name": m} for m in
                    ("activeUsers", "newUsers", "sessions", "engagedSessions", "screenPageViews", "userEngagementDuration")]
    first = batch_run(token, prop, [
        # 0: weekly totals for the last 5 ISO weeks (this + 4 before)
        {"dateRanges": [dr(avg_start, end, "all")],
         "dimensions": [{"name": "isoYearIsoWeek"}],
         "metrics": week_metrics},
        # 1: top pages, this week and last
        {"dateRanges": [cur, prev],
         "dimensions": [{"name": "pagePath"}, {"name": "pageTitle"}],
         "metrics": [{"name": "screenPageViews"}],
         "orderBys": [{"metric": {"metricName": "screenPageViews"}, "desc": True}],
         "limit": 200},
        # 2: channels
        {"dateRanges": [cur, prev],
         "dimensions": [{"name": "sessionDefaultChannelGroup"}],
         "metrics": [{"name": "sessions"}],
         "orderBys": [{"metric": {"metricName": "sessions"}, "desc": True}]},
        # 3: devices
        {"dateRanges": [cur],
         "dimensions": [{"name": "deviceCategory"}],
         "metrics": [{"name": "activeUsers"}]},
        # 4: cities
        {"dateRanges": [cur],
         "dimensions": [{"name": "city"}, {"name": "region"}],
         "metrics": [{"name": "activeUsers"}],
         "orderBys": [{"metric": {"metricName": "activeUsers"}, "desc": True}],
         "limit": 10},
    ])
    second = batch_run(token, prop, [
        # 5: referring sites
        {"dateRanges": [cur],
         "dimensions": [{"name": "sessionSource"}],
         "metrics": [{"name": "sessions"}],
         "orderBys": [{"metric": {"metricName": "sessions"}, "desc": True}],
         "limit": 8},
    ])
    reps = first + second
    return {
        "start": start.isoformat(), "end": end.isoformat(),
        "weekly": rows(reps[0]),
        "pages": rows(reps[1]),
        "channels": rows(reps[2]),
        "devices": rows(reps[3]),
        "cities": rows(reps[4]),
        "sources": rows(reps[5]),
    }


# ---------------------------------------------------------------- shape

def by_range(rs: list[dict], key) -> dict:
    """{key: {'cur': x, 'prev': y}} for reports run with two named date ranges."""
    out: dict = {}
    for r in rs:
        k = key(r)
        metric = next(v for n, v in r.items() if isinstance(v, float))
        out.setdefault(k, {"cur": 0.0, "prev": 0.0})
        out[k][r.get("dateRange", "cur")] += metric
    return out


def pct(cur: float, base: float) -> str:
    if not base:
        return "new" if cur else "–"
    p = (cur - base) / base * 100
    return f"{'+' if p >= 0 else ''}{p:.0f}%"


def color(cur: float, base: float) -> str:
    if not base or abs(cur - base) / base < 0.05:
        return "#666"
    return "#1a7f37" if cur > base else "#c0392b"


def fmt_dur(seconds: float) -> str:
    m, s = divmod(int(round(seconds)), 60)
    return f"{m}m {s:02d}s"


def short_title(title: str) -> str:
    for suffix in (" - South Florida Ski & Adventure Club", " - Boca Ski Club", " | Boca Ski Club", " | South Florida Ski & Adventure Club"):
        if title.endswith(suffix):
            title = title[: -len(suffix)]
    for prefix in ("Boca Ski Club - ",):
        if title.startswith(prefix):
            title = title[len(prefix):]
    return title or "(no title)"


def norm_path(path: str) -> str:
    """Fold /event-123/Registration, ?query etc. into one row per page."""
    path = path.split("?")[0]
    m = re.match(r"^/event-(\d+)", path, re.I)
    if m:
        return f"/event-{m.group(1)}"
    return path.rstrip("/").lower() or "/"


def build(d: dict) -> tuple[str, str]:
    weekly = sorted(d["weekly"], key=lambda r: r["isoYearIsoWeek"])
    if not weekly:
        sys.exit("GA returned no data for the period.")
    cur_w = weekly[-1]
    prev_w = weekly[-2] if len(weekly) > 1 else {}
    base = weekly[:-1]

    def avg(m):
        return sum(r[m] for r in base) / len(base) if base else 0.0

    def eng(r):  # average engagement time per visitor
        return r.get("userEngagementDuration", 0) / r["activeUsers"] if r.get("activeUsers") else 0.0

    headline = [
        ("Visitors", "activeUsers"),
        ("New visitors", "newUsers"),
        ("Visits", "sessions"),
        ("Engaged visits (10s+ or 2+ pages)", "engagedSessions"),
        ("Page views", "screenPageViews"),
    ]
    start = dt.date.fromisoformat(d["start"])
    end = dt.date.fromisoformat(d["end"])
    period = f"{start:%a %b %-d} – {end:%a %b %-d, %Y}"

    td = 'style="padding:6px 10px;border-bottom:1px solid #eee"'
    tdr = 'style="padding:6px 10px;border-bottom:1px solid #eee;text-align:right"'
    th = 'style="padding:6px 10px;text-align:left;border-bottom:2px solid #1f3a5f;color:#1f3a5f"'
    thr = 'style="padding:6px 10px;text-align:right;border-bottom:2px solid #1f3a5f;color:#1f3a5f"'

    def table(head, body):
        h = "".join(f"<th {thr if i else th}>{html.escape(c)}</th>" for i, c in enumerate(head))
        return (f'<table style="border-collapse:collapse;width:100%;font-size:14px;margin:6px 0 18px">'
                f"<tr>{h}</tr>{''.join(body)}</table>")

    def chg(c, b):
        return f'<span style="color:{color(c, b)}">{pct(c, b)}</span>'

    parts = [
        '<div style="font-family:Helvetica,Arial,sans-serif;max-width:680px;color:#222">',
        f'<h2 style="color:#1f3a5f;margin-bottom:2px">bocaskiclub.com weekly website report</h2>',
        f'<div style="color:#666;margin-bottom:16px">{period}</div>',
    ]

    # Headline numbers
    body = []
    for label, m in headline:
        body.append(f"<tr><td {td}>{label}</td><td {tdr}><b>{cur_w[m]:,.0f}</b></td>"
                    f"<td {tdr}>{chg(cur_w[m], prev_w.get(m, 0))}</td>"
                    f"<td {tdr}>{chg(cur_w[m], avg(m))}</td></tr>")
    e_cur = eng(cur_w)
    e_prev = eng(prev_w) if prev_w else 0
    e_avg = sum(eng(r) for r in base) / len(base) if base else 0
    body.append(f"<tr><td {td}>Avg. time engaged per visitor</td><td {tdr}><b>{fmt_dur(e_cur)}</b></td>"
                f"<td {tdr}>{chg(e_cur, e_prev)}</td><td {tdr}>{chg(e_cur, e_avg)}</td></tr>")
    parts.append('<h3 style="color:#1f3a5f">Headline numbers</h3>')
    parts.append(table(["", "This week", "vs last week", "vs 4-wk avg"], body))

    # Pages
    pages = by_range(d["pages"], lambda r: norm_path(r["pagePath"]))
    titles = {}
    for r in sorted(d["pages"], key=lambda r: -r["screenPageViews"]):
        titles.setdefault(norm_path(r["pagePath"]), short_title(r["pageTitle"]))
    top = sorted(pages.items(), key=lambda kv: -kv[1]["cur"])[:10]
    body = []
    for path, v in top:
        link = f'<a href="{SITE}{html.escape(path)}" style="color:#1f3a5f;text-decoration:none">{html.escape(titles[path])}</a>'
        body.append(f"<tr><td {td}>{link}</td><td {tdr}>{v['cur']:,.0f}</td><td {tdr}>{chg(v['cur'], v['prev'])}</td></tr>")
    parts.append('<h3 style="color:#1f3a5f">Top 10 pages</h3>')
    parts.append(table(["Page", "Views", "vs last week"], body))

    # Trips and events
    events = [(p, v) for p, v in pages.items() if p.startswith("/event-") and (v["cur"] or v["prev"])]
    events.sort(key=lambda kv: -kv[1]["cur"])
    body = []
    for path, v in events[:12]:
        link = f'<a href="{SITE}{html.escape(path)}" style="color:#1f3a5f;text-decoration:none">{html.escape(titles[path])}</a>'
        body.append(f"<tr><td {td}>{link}</td><td {tdr}>{v['cur']:,.0f}</td><td {tdr}>{chg(v['cur'], v['prev'])}</td></tr>")
    for path, label in KEY_PAGES.items():
        v = pages.get(path, {"cur": 0, "prev": 0})
        body.append(f"<tr><td {td}><i>{label}</i></td><td {tdr}>{v['cur']:,.0f}</td><td {tdr}>{chg(v['cur'], v['prev'])}</td></tr>")
    parts.append('<h3 style="color:#1f3a5f">Trips, events and key pages</h3>')
    parts.append(table(["Page", "Views", "vs last week"], body))

    # Channels
    ch = by_range(d["channels"], lambda r: r["sessionDefaultChannelGroup"])
    total = sum(v["cur"] for v in ch.values()) or 1
    body = [f"<tr><td {td}>{html.escape(k)}</td><td {tdr}>{v['cur']:,.0f}</td>"
            f"<td {tdr}>{v['cur'] / total:.0%}</td><td {tdr}>{chg(v['cur'], v['prev'])}</td></tr>"
            for k, v in sorted(ch.items(), key=lambda kv: -kv[1]["cur"]) if v["cur"] or v["prev"]]
    parts.append('<h3 style="color:#1f3a5f">How visitors found the site</h3>')
    parts.append(table(["Channel", "Visits", "Share", "vs last week"], body))
    srcs = [r for r in d["sources"] if r["sessionSource"] not in ("(direct)", "(not set)")][:6]
    if srcs:
        parts.append('<div style="font-size:13px;color:#555;margin:-8px 0 18px">Top sources: '
                     + ", ".join(f"{html.escape(r['sessionSource'])} ({r['sessions']:,.0f})" for r in srcs)
                     + "</div>")

    # Devices and cities
    dv = {r["deviceCategory"]: r["activeUsers"] for r in d["devices"]}
    dtot = sum(dv.values()) or 1
    dev_line = ", ".join(f"{k.title()} {v / dtot:.0%}" for k, v in sorted(dv.items(), key=lambda kv: -kv[1]))
    cities = [r for r in d["cities"] if r["city"] != "(not set)"][:8]
    parts.append('<h3 style="color:#1f3a5f">Who is visiting</h3>')
    parts.append(f'<div style="font-size:14px;margin-bottom:8px"><b>Devices:</b> {html.escape(dev_line)}</div>')
    parts.append('<div style="font-size:14px"><b>Top cities:</b> '
                 + ", ".join(f"{html.escape(r['city'])} ({r['activeUsers']:,.0f})" for r in cities)
                 + "</div>")

    parts.append('<p style="font-size:12px;color:#888;margin-top:24px">Source: Google Analytics 4 for bocaskiclub.com. '
                 "Weeks run Monday to Sunday. 4-week average is the four weeks before this one. "
                 "Visitors are counted once per week; visits are separate sessions.</p></div>")

    summary = (f"bocaskiclub.com, {period}: {cur_w['activeUsers']:,.0f} visitors "
               f"({pct(cur_w['activeUsers'], prev_w.get('activeUsers', 0))} vs last week), "
               f"{cur_w['screenPageViews']:,.0f} page views. Top page: "
               f"{titles[top[0][0]] if top else 'n/a'}.")
    return "\n".join(parts), summary


# ---------------------------------------------------------------- sample data

def sample(today: dt.date) -> dict:
    """Made-up numbers for previewing the layout only."""
    start, end, prev_start, prev_end, avg_start = weeks(today)
    weekly = []
    for i, (u, n, s, v, e) in enumerate([(210, 150, 260, 820, 24000), (190, 140, 240, 760, 21000),
                                         (240, 170, 300, 900, 27000), (220, 160, 280, 850, 25000),
                                         (265, 190, 330, 1010, 30500)]):
        wk = avg_start + dt.timedelta(days=7 * i)
        y, w, _ = wk.isocalendar()
        weekly.append({"isoYearIsoWeek": f"{y}{w:02d}", "activeUsers": u, "newUsers": n,
                       "sessions": s, "engagedSessions": s * 0.6, "screenPageViews": v, "userEngagementDuration": e})
    pg = [("/", "Home", 310, 280), ("/trips", "Trips", 140, 120), ("/event-6631536", "Steamboat 2027", 95, 70),
          ("/snow-report", "Snow Report", 88, 40), ("/event-6685081", "Whitefish 2027", 72, 75),
          ("/join", "Join", 55, 48), ("/events", "Social Events", 50, 52),
          ("/event-6959063", "Ski Club Happy Hour at Lazy Dog", 41, 12), ("/page-18158", "Snow Ball", 30, 60),
          ("/ski-trips-from-south-florida", "How It Works", 28, 25), ("/about", "About Us", 22, 19),
          ("/event-6693377", "Vail 2027", 20, 26)]
    pages = []
    for p, t, c, pr in pg:
        pages.append({"pagePath": p, "pageTitle": t, "dateRange": "cur", "screenPageViews": float(c)})
        pages.append({"pagePath": p, "pageTitle": t, "dateRange": "prev", "screenPageViews": float(pr)})
    chans = []
    for c, a, b in [("Organic Search", 140, 120), ("Direct", 95, 80), ("Organic Social", 45, 25),
                    ("Email", 30, 8), ("Referral", 20, 7)]:
        chans += [{"sessionDefaultChannelGroup": c, "dateRange": "cur", "sessions": float(a)},
                  {"sessionDefaultChannelGroup": c, "dateRange": "prev", "sessions": float(b)}]
    return {
        "start": start.isoformat(), "end": end.isoformat(), "weekly": weekly, "pages": pages,
        "channels": chans,
        "devices": [{"deviceCategory": "mobile", "activeUsers": 170.0}, {"deviceCategory": "desktop", "activeUsers": 90.0},
                    {"deviceCategory": "tablet", "activeUsers": 5.0}],
        "cities": [{"city": c, "region": "Florida", "activeUsers": float(n)} for c, n in
                   [("Boca Raton", 80), ("Delray Beach", 35), ("Fort Lauderdale", 22), ("Miami", 18),
                    ("West Palm Beach", 15), ("Boynton Beach", 12), ("New York", 8), ("Steamboat Springs", 6)]],
        "sources": [{"sessionSource": s, "sessions": float(n)} for s, n in
                    [("google", 135), ("(direct)", 95), ("facebook.com", 30), ("wildapricot", 28),
                     ("instagram.com", 15), ("bing", 5)]],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--summary")
    ap.add_argument("--sample", action="store_true", help="fake data, for a layout preview")
    ap.add_argument("--today", help="YYYY-MM-DD, defaults to today (US Eastern)")
    a = ap.parse_args()
    if a.today:
        today = dt.date.fromisoformat(a.today)
    else:
        from zoneinfo import ZoneInfo
        today = dt.datetime.now(ZoneInfo("America/New_York")).date()
    data = sample(today) if a.sample else fetch(today)
    page, summary = build(data)
    if a.sample:
        page = page.replace("weekly website report</h2>",
                            'weekly website report</h2><div style="background:#fff3cd;padding:6px 10px;'
                            'margin:6px 0">SAMPLE DATA: layout preview only, not real numbers</div>', 1)
    with open(a.out, "w") as f:
        f.write(page)
    if a.summary:
        with open(a.summary, "w") as f:
            f.write(summary + "\n")
    print(summary)


if __name__ == "__main__":
    main()
