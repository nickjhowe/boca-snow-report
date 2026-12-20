#!/usr/bin/env python3
"""Weekly bocaskiclub.com website report from Google Analytics 4.

Reads:
  GA_SERVICE_ACCOUNT_B64  base64 of the service account JSON key
                          (GA_SERVICE_ACCOUNT_JSON with the raw JSON also works)
  GA_PROPERTY_ID          numeric GA4 property id

Writes an HTML email for the Boca Ski Club board (and a plain-text version) for
the most recent complete Monday-Sunday week, compared with the week before.

The email is laid out with tables and inline styles so it renders in Gmail and
Outlook, at 640px on desktop and stacked on phones. Its written lines ("The
short version", the bot-traffic check, the flyer suggestion) come from fixed
rules in build(), never from free text, so every number is straight from GA.
Past trips and other site fixes are left out on purpose: they belong in the
webmaster's own report.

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
         "dimensions": [{"name": "city"}, {"name": "country"}],
         "metrics": [{"name": "activeUsers"}],
         "orderBys": [{"metric": {"metricName": "activeUsers"}, "desc": True}],
         "limit": 10},
    ])
    second = batch_run(token, prop, [
        # 5: sources (grouped into plain-English rows in build()), this week and last
        {"dateRanges": [cur, prev],
         "dimensions": [{"name": "sessionSource"}],
         "metrics": [{"name": "sessions"}],
         "orderBys": [{"metric": {"metricName": "sessions"}, "desc": True}],
         "limit": 200},
    ])
    reps = first + second
    gsc = None
    try:
        gsc = fetch_gsc(start, end, prev_start, prev_end)
    except Exception as e:  # never let search terms stop the main report
        print(f"Search Console skipped: {e}", file=sys.stderr)
    return {
        "gsc": gsc,
        "start": start.isoformat(), "end": end.isoformat(),
        "weekly": rows(reps[0]),
        "pages": rows(reps[1]),
        "channels": rows(reps[2]),
        "devices": rows(reps[3]),
        "cities": rows(reps[4]),
        "sources": rows(reps[5]),
    }


# ---------------------------------------------------------------- Search Console

GSC_API = "https://searchconsole.googleapis.com/webmasters/v3"


def gsc_token() -> str | None:
    """Access token from Nick's OAuth refresh token (GSC_CLIENT_ID/SECRET/REFRESH_TOKEN)."""
    v = {k: os.environ.get(k, "").strip().strip('"').strip("'")
         for k in ("GSC_CLIENT_ID", "GSC_CLIENT_SECRET", "GSC_REFRESH_TOKEN")}
    # The client ID isn't secret (it appears in every Google sign-in link), so default it.
    v["GSC_CLIENT_ID"] = v["GSC_CLIENT_ID"] or "267165704212-6au5khqesm3igpabdu90k1vrboluaq6u.apps.googleusercontent.com"
    if not all(v.values()):
        return None
    body = urllib.parse.urlencode({"client_id": v["GSC_CLIENT_ID"], "client_secret": v["GSC_CLIENT_SECRET"],
                                   "refresh_token": v["GSC_REFRESH_TOKEN"], "grant_type": "refresh_token"}).encode()
    with urllib.request.urlopen("https://oauth2.googleapis.com/token", body, timeout=30) as r:
        return json.load(r)["access_token"]


def gsc_call(token: str, path: str, payload: dict | None = None) -> dict:
    req = urllib.request.Request(f"{GSC_API}/{path}", data=json.dumps(payload).encode() if payload else None,
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def fetch_gsc(start, end, prev_start, prev_end) -> dict | None:
    token = gsc_token()
    if not token:
        return None
    sites = [x["siteUrl"] for x in gsc_call(token, "sites").get("siteEntry", [])
             if "bocaskiclub.com" in x["siteUrl"] and x.get("permissionLevel") != "siteUnverifiedUser"]
    if not sites:
        raise RuntimeError("bocaskiclub.com not found in Search Console")
    site = sorted(sites, key=lambda u: not u.startswith("sc-domain:"))[0]
    path = f"sites/{urllib.parse.quote(site, safe='')}/searchAnalytics/query"

    def q(a, b, dims, limit=25):
        return gsc_call(token, path, {"startDate": a.isoformat(), "endDate": b.isoformat(),
                                      "dimensions": dims, "rowLimit": limit}).get("rows", [])
    tot = lambda rs: {"clicks": sum(r["clicks"] for r in rs), "impressions": sum(r["impressions"] for r in rs)}
    prev_q = {r["keys"][0]: r for r in q(prev_start, prev_end, ["query"], 250)}
    return {
        "site": site,
        "total": tot(q(start, end, [])), "total_prev": tot(q(prev_start, prev_end, [])),
        "queries": [{"query": r["keys"][0], "clicks": r["clicks"], "impressions": r["impressions"],
                     "position": r["position"], "prev_clicks": prev_q.get(r["keys"][0], {}).get("clicks", 0)}
                    for r in q(start, end, ["query"], 250)],
    }


# ---------------------------------------------------------------- shape

NAVY, BLUE, ORANGE, GREY, INK = "#1e3a5f", "#1d4ed8", "#9a3412", "#4b5563", "#1f2937"
FONT = "Arial,Helvetica,sans-serif"
DIRECT = "Typed in directly, or unknown"
MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def by_range(rs: list[dict], key) -> dict:
    """{key: {'cur': x, 'prev': y}} for reports run with two named date ranges."""
    out: dict = {}
    for r in rs:
        k = key(r)
        metric = next(v for n, v in r.items() if isinstance(v, float))
        out.setdefault(k, {"cur": 0.0, "prev": 0.0})
        out[k][r.get("dateRange", "cur")] += metric
    return out


def pct_val(cur: float, base: float) -> float:
    return (cur - base) / base * 100 if base else 0.0


def pct(cur: float, base: float) -> str:
    """Signed percent change, for the plain-text summary."""
    if not base:
        return "new" if cur else "–"
    p = pct_val(cur, base)
    return f"{'+' if p >= 0 else ''}{p:.0f}%"


def change(cur: float, prev: float, pct_from: float = 20) -> tuple[str, str]:
    """(text, colour) for a change. Small bases show a count, not a percent."""
    if cur == prev:
        return ("no change" if cur else "—"), GREY
    if not prev:
        return "new", GREY
    if prev >= pct_from:
        p = pct_val(cur, prev)
        if abs(p) < 5:
            return f"{'▲' if p > 0 else '▼'} {abs(p):.0f}%", GREY
        return (f"▲ {p:.0f}%", BLUE) if p > 0 else (f"▼ {-p:.0f}%", ORANGE)
    d = cur - prev
    return (f"+{d:,.0f}", BLUE) if d > 0 else (f"−{-d:,.0f}", ORANGE)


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


def event_date(title: str) -> dt.date | None:
    """Last day of the month (or year) named in a trip title, e.g. 'Vail Jan 2027'."""
    m = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+(20\d\d)\b", title, re.I)
    if m:
        y, mo = int(m.group(2)), MONTHS[m.group(1).lower()]
        nxt = dt.date(y + (mo == 12), mo % 12 + 1, 1)
        return nxt - dt.timedelta(days=1)
    m = re.search(r"\b(20\d\d)\b", title)
    if m:
        return dt.date(int(m.group(1)), 12, 31)
    return None


def source_group(src: str) -> str:
    s = (src or "").lower()
    if s in ("(direct)", "(not set)", ""):
        return DIRECT
    if s == "flyer":
        return "Gym flyer QR code"
    if "personify" in s:
        return "Back from paying online"
    if any(k in s for k in ("chatgpt", "openai", "perplexity", "claude.ai", "gemini", "copilot")):
        return "ChatGPT & other AI assistants"
    if "mail" not in s and any(k in s for k in ("google", "bing", "duckduckgo", "yahoo", "ecosia", "brave", "baidu", "yandex")):
        return "Google, Bing & other searches"
    if any(k in s for k in ("facebook", "instagram", "fb.", "meta.")):
        return "Facebook & Instagram"
    if "meetup" in s:
        return "Meetup"
    return "Other websites"


def date_range_label(start: dt.date, end: dt.date) -> str:
    if start.year != end.year:
        return f"{start:%b %-d, %Y} – {end:%b %-d, %Y}"
    if start.month != end.month:
        return f"{start:%b %-d} – {end:%b %-d, %Y}"
    return f"{start:%b %-d} – {end:%-d, %Y}"


# ---------------------------------------------------------------- html pieces

def esc(s) -> str:
    return html.escape(str(s))


def card(inner: str, bg: str = "#ffffff", border: str = "") -> str:
    b = f"border:1px solid {border};" if border else ""
    return (f'<tr><td style="padding:0 0 14px 0">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
            f'style="background:{bg};{b}border-radius:10px">'
            f'<tr><td style="padding:20px 22px">{inner}</td></tr></table></td></tr>')


def h2(text: str, colour: str = NAVY) -> str:
    return (f'<h2 style="margin:0 0 10px 0;font-family:{FONT};font-size:18px;line-height:24px;'
            f'color:{colour}">{text}</h2>')


def bar(share: float) -> str:
    w = max(1, min(100, round(share * 100)))
    rest = (f'<td bgcolor="#e3e8ef" style="background:#e3e8ef;font-size:0;line-height:0">&nbsp;</td>'
            if w < 100 else "")
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
            f'<td width="{w}%" height="8" bgcolor="{NAVY}" style="background:{NAVY};font-size:0;line-height:0">&nbsp;</td>'
            f'{rest}</tr></table>')


TH = (f'style="padding:8px 6px;border-bottom:2px solid {NAVY};font-family:{FONT};font-size:11px;'
      f'font-weight:bold;letter-spacing:.04em;text-transform:uppercase;color:{GREY};text-align:%s"')
TD = f'style="padding:9px 6px;border-bottom:1px solid #e3e8ef;font-family:{FONT};font-size:14px;color:{INK};text-align:%s;%s"'


def th(text: str, width: str, align: str = "left", cls: str = "") -> str:
    c = f' class="{cls}"' if cls else ""
    return f'<th{c} width="{width}" {TH % align}>{text}</th>'


def td(text: str, align: str = "left", extra: str = "", cls: str = "") -> str:
    c = f' class="{cls}"' if cls else ""
    return f"<td{c} {TD % (align, extra)}>{text}</td>"


def table(head: str, body: list[str]) -> str:
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
            f"<tr>{head}</tr>{''.join(body)}</table>")


def kpi(label: str, value: str, chg: tuple[str, str], note: str) -> str:
    text, colour = chg
    return (f'<td class="kpi" width="25%" valign="top" style="padding:0 4px 8px 4px">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
            f'style="background:#ffffff;border-radius:10px"><tr><td style="padding:14px 12px;font-family:{FONT}">'
            f'<div style="font-size:12px;font-weight:bold;color:{GREY}">{esc(label)}</div>'
            f'<div style="font-size:28px;line-height:36px;font-weight:bold;color:#111827">{value}</div>'
            f'<div style="font-size:12px;font-weight:bold;color:{colour}">{esc(text)} '
            f'<span style="font-weight:normal;color:#6b7280">{esc(note)}</span></div>'
            f"</td></tr></table></td>")


def bullet(text: str, tone: str) -> str:
    dot = ORANGE if tone == "bad" else NAVY
    return (f'<tr><td width="18" valign="top" style="padding:8px 0 0 0;font-size:0;line-height:0">'
            f'<div style="width:8px;height:8px;border-radius:4px;background:{dot}">&nbsp;</div></td>'
            f'<td style="padding:0 0 10px 0;font-family:{FONT};font-size:15px;line-height:22px;color:{INK}">{text}</td></tr>')


# ---------------------------------------------------------------- build

def build(d: dict) -> tuple[str, str]:
    weekly = sorted(d["weekly"], key=lambda r: r["isoYearIsoWeek"])
    if not weekly:
        sys.exit("GA returned no data for the period.")
    cur_w = weekly[-1]
    prev_w = weekly[-2] if len(weekly) > 1 else {}

    def p(m):
        return prev_w.get(m, 0.0)

    start = dt.date.fromisoformat(d["start"])
    end = dt.date.fromisoformat(d["end"])
    period = date_range_label(start, end)

    visits, visits_p = cur_w["sessions"], p("sessions")
    engaged, engaged_p = cur_w["engagedSessions"], p("engagedSessions")
    rate = engaged / visits if visits else 0.0
    rate_p = engaged_p / visits_p if visits_p else 0.0
    visitors = cur_w["activeUsers"]

    # Pages: upcoming trips & events (past ones are left to the webmaster report)
    pages = by_range(d["pages"], lambda r: norm_path(r["pagePath"]))
    titles: dict = {}
    for r in sorted(d["pages"], key=lambda r: -r["screenPageViews"]):
        titles.setdefault(norm_path(r["pagePath"]), short_title(r["pageTitle"]))
    upcoming = []
    for path, v in pages.items():
        if not path.startswith("/event-") or not (v["cur"] or v["prev"]):
            continue
        when = event_date(titles[path])
        if when is not None and when < start:
            continue
        upcoming.append((titles[path], v))
    upcoming.sort(key=lambda tv: (-tv[1]["cur"], -tv[1]["prev"]))
    trip_cur = sum(v["cur"] for _, v in upcoming)
    trip_prev = sum(v["prev"] for _, v in upcoming)
    join = pages.get("/join", {"cur": 0.0, "prev": 0.0})

    # Sources, grouped into plain English
    # Left out: the old bocaskiclub.wildapricot.org address only forwards crawlers to the site.
    src = by_range([r for r in d["sources"] if "wildapricot" not in r["sessionSource"].lower()],
                   lambda r: source_group(r["sessionSource"]))
    flyer = src.get("Gym flyer QR code", {"cur": 0.0, "prev": 0.0})

    # Is this week's jump real? Fixed rules, no judgement calls.
    suspicious = (visits_p > 0 and visits >= 1.5 * visits_p
                  and rate_p - rate >= 0.08 and engaged < 1.2 * engaged_p)

    # ---- The short version
    bullets: list[tuple[str, str]] = []
    if suspicious:
        bullets.append((f"<b>Visits rose {pct_val(visits, visits_p):.0f}%, but most of the extra traffic doesn’t "
                        f"look like real people.</b> Engaged visits went from {engaged_p:,.0f} to {engaged:,.0f}.", "bad"))
    else:
        if engaged_p:
            pv = pct_val(engaged, engaged_p)
            t = f"{'up' if pv >= 0 else 'down'} {abs(pv):.0f}% on last week"
        else:
            t = "none last week"
        bullets.append((f"<b>{engaged:,.0f} engaged visits</b> ({t}), out of {visits:,.0f} visits in total.",
                        "bad" if engaged < engaged_p * 0.95 else "good"))
    if upcoming and upcoming[0][1]["cur"]:
        top_t, top_v = upcoming[0]
        line = f"<b>{esc(top_t)} drew the most interest:</b> {top_v['cur']:,.0f} views"
        if top_v["prev"] >= 10:
            pv = pct_val(top_v["cur"], top_v["prev"])
            line += f", {'up' if pv >= 0 else 'down'} {abs(pv):.0f}% on last week"
        movers = [(t, pct_val(v["cur"], v["prev"])) for t, v in upcoming[1:] if v["prev"] >= 20]
        ups = [m for m in movers if m[1] >= 50]
        downs = [m for m in movers if m[1] <= -30]
        extra = []
        if ups:
            t, pv = max(ups, key=lambda m: m[1])
            extra.append(f"{esc(t)} up {pv:.0f}%")
        if downs:
            t, pv = min(downs, key=lambda m: m[1])
            extra.append(f"{esc(t)} down {-pv:.0f}%")
        line += "." + (f" {'; '.join(extra)}." if extra else "")
        bullets.append((line, "good"))
    if flyer["cur"]:
        line = (f"<b>The gym flyers brought {flyer['cur']:,.0f} visit{'s' if flyer['cur'] != 1 else ''}</b> "
                f"through the QR code")
        line += f" (last week {flyer['prev']:,.0f})." if flyer["prev"] else "."
        bullets.append((line, "good"))
    line = f"<b>The Join page had {join['cur']:,.0f} views</b>"
    line += f" (last week {join['prev']:,.0f})." if join["prev"] or join["cur"] else "."
    bullets.append((line, "bad" if join["cur"] < join["prev"] else "good"))

    parts = []
    head = (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
            f'style="background:{NAVY};border-radius:10px"><tr>'
            f'<td style="padding:22px;font-family:{FONT};color:#ffffff">'
            f'<div style="font-size:12px;font-weight:bold;letter-spacing:.08em;text-transform:uppercase;color:#c3d4ea">'
            f'Boca Ski Club · Website report</div>'
            f'<h1 id="report-title" style="margin:6px 0 0 0;font-size:26px;line-height:32px;font-weight:bold;color:#ffffff">'
            f'Week of {esc(period)}</h1>'
            f'<div style="padding-top:6px;font-size:12px;line-height:18px;color:#c3d4ea">bocaskiclub.com · compared with the week before</div>'
            f'</td></tr></table>')
    parts.append(f'<tr><td style="padding:0 0 14px 0">{head}</td></tr>')

    parts.append(card(h2("The short version")
                      + '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
                      + "".join(bullet(t, tone) for t, tone in bullets) + "</table>"))

    # ---- KPI tiles
    tiles = [
        kpi("Engaged visits", f"{engaged:,.0f}", change(engaged, engaged_p), f"was {engaged_p:,.0f}"),
        kpi("Trip & event views", f"{trip_cur:,.0f}", change(trip_cur, trip_prev), f"was {trip_prev:,.0f}"),
        kpi("Join page views", f"{join['cur']:,.0f}", change(join["cur"], join["prev"]), f"was {join['prev']:,.0f}"),
        kpi("All visitors", f"{visitors:,.0f}", (change(visitors, p("activeUsers"))[0], GREY),
            "see below" if suspicious else f"was {p('activeUsers'):,.0f}"),
    ]
    parts.append('<tr><td style="padding:0 0 14px 0">'
                 '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
                 f'<tr>{"".join(tiles)}</tr></table>'
                 f'<div style="padding:0 4px;font-family:{FONT};font-size:12px;line-height:18px;color:{GREY}">'
                 "An engaged visit lasted at least 10 seconds or opened 2+ pages. It is the best measure of real interest."
                 "</div></td></tr>")

    # ---- Upcoming trips & events
    if upcoming:
        shown = upcoming[:10]
        top = max(v["cur"] for _, v in shown) or 1
        body = []
        for t, v in shown:
            text, colour = change(v["cur"], v["prev"])
            body.append("<tr>" + td(f"<b>{esc(t)}</b>") + td(f"<b>{v['cur']:,.0f}</b>", "right")
                        + td(bar(v["cur"] / top), cls="bar") + td(text, "right", f"font-weight:bold;color:{colour}") + "</tr>")
        text, colour = change(trip_cur, trip_prev)
        foot = f"border-top:2px solid {NAVY};border-bottom:0;font-weight:bold;"
        body.append("<tr>" + td("Total, all upcoming", extra=foot) + td(f"{trip_cur:,.0f}", "right", foot)
                    + td("&nbsp;", extra=foot, cls="bar") + td(text, "right", foot + f"color:{colour}") + "</tr>")
        head = (th("Trip / event", "44%") + th("Views", "14%", "right") + th("&nbsp;", "24%", cls="bar")
                + th("Change", "18%", "right"))
        parts.append(card(h2("Interest in upcoming trips &amp; events") + table(head, body)))

    # ---- Where visitors came from
    rows_ = sorted(((k, v) for k, v in src.items() if v["cur"] and k != DIRECT), key=lambda kv: -kv[1]["cur"])
    if DIRECT in src and src[DIRECT]["cur"]:
        rows_.append((DIRECT, src[DIRECT]))
    body = []
    for i, (k, v) in enumerate(rows_):
        text, colour = change(v["cur"], v["prev"])
        muted = k in (DIRECT, "Other websites")
        name = esc(k) if muted else f"<b>{esc(k)}</b>"
        last = "border-bottom:0;" if i == len(rows_) - 1 else ""
        body.append("<tr>" + td(name, extra=last + (f"color:{GREY};" if muted else ""))
                    + td(f"<b>{v['cur']:,.0f}</b>", "right", last)
                    + td(text, "right", last + f"font-weight:bold;color:{colour}") + "</tr>")
    head = th("Source", "56%") + th("Visits", "18%", "right") + th("Change", "26%", "right")
    parts.append(card(h2("Where visitors came from") + table(head, body)))

    # ---- What people searched on Google (Search Console; skipped when not configured)
    g = d.get("gsc")
    if g and (g["total"]["impressions"] or g["queries"]):
        qs = sorted(g["queries"], key=lambda r: (-r["clicks"], -r["impressions"]))[:10]
        body = []
        for i, r in enumerate(qs):
            last = "border-bottom:0;" if i == len(qs) - 1 else ""
            body.append("<tr>" + td(f"<b>{esc(r['query'])}</b>", extra=last)
                        + td(f"{r['clicks']:,.0f}", "right", last)
                        + td(f"{r['impressions']:,.0f}", "right", last)
                        + td(f"{r['position']:.0f}", "right", last + f"color:{GREY};") + "</tr>")
        t, tp = g["total"], g["total_prev"]
        ctext, ccol = change(t["clicks"], tp["clicks"])
        intro = (f'<div style="font-family:{FONT};font-size:14px;line-height:21px;color:{INK};padding-bottom:8px">'
                 f"The club showed up in Google searches <b>{t['impressions']:,.0f} times</b> and got "
                 f"<b>{t['clicks']:,.0f} clicks</b> "
                 f'(<span style="color:{ccol};font-weight:bold">{ctext}</span> vs last week).</div>')
        head = (th("Search term", "52%") + th("Clicks", "16%", "right") + th("Shown", "16%", "right")
                + th("Rank", "16%", "right"))
        note = (f'<div style="font-family:{FONT};font-size:12px;line-height:18px;color:{GREY};padding-top:8px">'
                "From Google Search Console. Google hides rare searches for privacy, and the last day or two "
                "of the week may still be filling in. Rank is the average position in Google results.</div>")
        parts.append(card(h2("What people searched on Google") + intro
                          + (table(head, body) if body else "") + note))
    elif g:  # connected, but Google hasn't collected any search data yet
        parts.append(card(h2("What people searched on Google")
                          + f'<div style="font-family:{FONT};font-size:14px;line-height:21px;color:{GREY}">'
                            "Coming soon. The site was only recently connected to Google Search Console, so Google "
                            "is still collecting data. The search terms people use to find the club will start "
                            "appearing here in the next week or two.</div>"))

    # ---- Why the jump isn't real growth (only when the rules say so)
    if suspicious:
        signs = []
        cities = [r for r in d["cities"] if r.get("city") not in ("(not set)", None)]
        if cities:
            c0 = cities[0]
            if c0.get("country") not in ("United States", "(not set)") and c0["activeUsers"] >= 0.05 * visitors:
                place = c0["city"] if c0["city"] == c0.get("country") else f"{c0['city']}, {c0.get('country', '')}"
                s = f"The top city was <b>{esc(place)} ({c0['activeUsers']:,.0f} visitors)</b>"
                if len(cities) >= 4 and c0["activeUsers"] > sum(r["activeUsers"] for r in cities[1:4]):
                    s += ", more than the next three cities combined"
                signs.append(s + ".")
        dv = {r["deviceCategory"]: r["activeUsers"] for r in d["devices"]}
        dtot = sum(dv.values())
        if dtot and dv.get("desktop", 0) / dtot >= 0.75:
            signs.append(f"<b>{dv['desktop'] / dtot:.0%} were on desktop computers</b>, an unusually high share.")
        if visitors and cur_w.get("newUsers", 0) / visitors >= 0.9:
            signs.append(f"<b>{cur_w['newUsers'] / visitors:.0%} had never visited before.</b>")
        if DIRECT in src and visits and src[DIRECT]["cur"] / visits >= 0.6:
            signs.append(f"<b>{src[DIRECT]['cur'] / visits:.0%} arrived with no known source.</b>")
        signs.append(f"Only <b>{rate:.0%} of visits were engaged</b>, down from {rate_p:.0%} the week before.")
        inner = (h2("Why the jump isn’t real growth", ORANGE)
                 + f'<div style="font-family:{FONT};font-size:14px;line-height:21px;color:{INK};padding-bottom:8px">'
                   "Most of the extra visits look like automated traffic rather than skiers:</div>"
                 + "".join(f'<div style="font-family:{FONT};font-size:14px;line-height:21px;color:{INK};padding:0 0 6px 0">• {s}</div>'
                           for s in signs)
                 + f'<div style="font-family:{FONT};font-size:14px;line-height:21px;color:{GREY};padding-top:4px">'
                   "Nothing is broken. This is common for small sites and costs the club nothing.</div>")
        parts.append(card(inner, "#fff6f0", "#f3d3bf"))

    # ---- Suggested next step (board-level only; site fixes go in the webmaster report)
    if flyer["cur"]:
        parts.append(card(h2("Suggested next step")
                          + f'<div style="font-family:{FONT};font-size:14px;line-height:21px;color:{INK}">'
                            f"<b>Flyers:</b> the gym flyer QR code brought {flyer['cur']:,.0f} "
                            f"visit{'s' if flyer['cur'] != 1 else ''} this week. Worth putting flyers up in more gyms.</div>"))

    parts.append(f'<tr><td style="padding:2px 6px 8px 6px;font-family:{FONT};font-size:12px;line-height:18px;color:{GREY}">'
                 "Data from Google Analytics for bocaskiclub.com, Monday to Sunday. “Was” figures are last week. "
                 "Changes are shown as counts instead of percentages when last week was under 20. "
                 "Questions? Just reply to this email.</td></tr>")

    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Boca Ski Club website report, week of {esc(period)}</title>
<style>
@media (max-width:480px){{
  .wrap{{width:100% !important}}
  .kpi{{display:inline-block !important;width:50% !important;box-sizing:border-box}}
  .bar{{display:none !important}}
}}
</style></head>
<body style="margin:0;padding:0;background:#eef2f6">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#eef2f6">
<tr><td align="center" style="padding:20px 12px">
<table role="presentation" class="wrap" width="640" cellpadding="0" cellspacing="0" border="0" style="width:640px;max-width:640px">
{chr(10).join(parts)}
</table></td></tr></table></body></html>
"""

    plain = re.compile(r"<[^>]+>")
    summary_lines = [f"Boca Ski Club website report, week of {period}", ""]
    summary_lines += ["- " + html.unescape(plain.sub("", t)) for t, _ in bullets]
    summary_lines += ["",
                      f"Engaged visits: {engaged:,.0f} ({pct(engaged, engaged_p)} vs last week)",
                      f"Trip & event page views: {trip_cur:,.0f} ({pct(trip_cur, trip_prev)})",
                      f"Join page views: {join['cur']:,.0f} (last week {join['prev']:,.0f})",
                      f"All visitors: {visitors:,.0f} ({pct(visitors, p('activeUsers'))})"]
    if suspicious:
        summary_lines.append("Most of this week's extra traffic looks automated, not real visitors.")
    return page, "\n".join(summary_lines)


# ---------------------------------------------------------------- sample data

def sample(today: dt.date) -> dict:
    """Made-up numbers (shaped like a bot-traffic week) for previewing the layout only."""
    start, end, prev_start, prev_end, avg_start = weeks(today)
    weekly = []
    for i, (u, n, s, e, v) in enumerate([(260, 230, 340, 150, 860), (240, 210, 320, 140, 820),
                                         (250, 220, 330, 145, 840), (419, 386, 501, 160, 1032),
                                         (934, 899, 1057, 147, 1662)]):
        wk = avg_start + dt.timedelta(days=7 * i)
        y, w, _ = wk.isocalendar()
        weekly.append({"isoYearIsoWeek": f"{y}{w:02d}", "activeUsers": u, "newUsers": n,
                       "sessions": s, "engagedSessions": e, "screenPageViews": v, "userEngagementDuration": u * 30})
    yr = end.year
    pg = [("/", "South Florida Ski & Adventure Club", 296, 255), ("/trips", "Group Ski Trips from South Florida", 507, 231),
          ("/event-1", f"Whitefish Feb {yr + 1}", 113, 40), (f"/event-2", f"Snow Ball {yr}", 93, 74),
          ("/event-3", f"Steamboat Jan {yr + 1}", 52, 81), ("/event-4", f"Vail Jan {yr + 1}", 41, 19),
          ("/event-5", f"Japan Mar {yr + 1}", 39, 26), ("/event-6", "Park City Utah", 32, 0),
          ("/event-7", f"Cortina D'Ampezzo, Italy Mar {yr - 1} (IKON)", 48, 0),
          ("/event-8", f"Vail, CO Jan {yr - 1} (EPIC)", 31, 1),
          ("/event-9", "Brazil & Argentina 10 Day Tour", 15, 1), ("/join", "Join", 15, 22),
          ("/events", "Social Events", 40, 27), ("/snow-report", "Snow Report", 2, 9)]
    pages = []
    for path, t, c, pr in pg:
        pages.append({"pagePath": path, "pageTitle": t, "dateRange": "cur", "screenPageViews": float(c)})
        pages.append({"pagePath": path, "pageTitle": t, "dateRange": "prev", "screenPageViews": float(pr)})
    chans = [{"sessionDefaultChannelGroup": c, "dateRange": r, "sessions": float(n)}
             for c, a, b in [("Direct", 851, 330), ("Organic Search", 111, 82), ("Referral", 60, 64)]
             for r, n in (("cur", a), ("prev", b))]
    srcs = [{"sessionSource": s, "dateRange": r, "sessions": float(n)}
            for s, a, b in [("(direct)", 851, 330), ("google", 102, 76), ("pay.personifycorp.com", 38, 35),
                            ("flyer", 30, 6), ("bocaskiclub.wildapricot.org", 19, 25), ("bing", 8, 6),
                            ("chatgpt.com", 5, 4)]
            for r, n in (("cur", a), ("prev", b))]
    return {
        "start": start.isoformat(), "end": end.isoformat(), "weekly": weekly, "pages": pages,
        "channels": chans,
        "devices": [{"deviceCategory": "desktop", "activeUsers": 850.0}, {"deviceCategory": "mobile", "activeUsers": 75.0},
                    {"deviceCategory": "tablet", "activeUsers": 2.0}],
        "cities": [{"city": c, "country": k, "activeUsers": float(n)} for c, k, n in
                   [("Singapore", "Singapore", 96), ("Miami", "United States", 31), ("New York", "United States", 16),
                    ("Boca Raton", "United States", 12), ("Chicago", "United States", 8)]],
        "sources": srcs,
        "gsc": {"site": "sc-domain:bocaskiclub.com",
                "total": {"clicks": 64, "impressions": 2210}, "total_prev": {"clicks": 51, "impressions": 1980},
                "queries": [{"query": q, "clicks": c, "impressions": i, "position": p, "prev_clicks": c}
                            for q, c, i, p in [("boca ski club", 31, 120, 1.2), ("ski club boca raton", 9, 85, 1.8),
                                               ("south florida ski club", 6, 210, 3.4),
                                               ("ski trips from florida", 3, 340, 8.9),
                                               ("group ski trips", 1, 520, 24.0)]]},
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
        page = page.replace('<h1 id="report-title"',
                            '<div style="background:#fff3cd;color:#000;padding:6px 10px;margin:8px 0">'
                            'SAMPLE DATA: layout preview only, not real numbers</div><h1 id="report-title"', 1)
    with open(a.out, "w") as f:
        f.write(page)
    if a.summary:
        with open(a.summary, "w") as f:
            f.write(summary + "\n")
    print(summary)


if __name__ == "__main__":
    main()
