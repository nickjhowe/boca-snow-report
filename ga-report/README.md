# Weekly website report (bocaskiclub.com)

A weekly email to the Boca Ski Club board summarising traffic on bocaskiclub.com,
from Google Analytics 4 and Google Search Console. Set up December 2026.

- **Script:** `ga-report/weekly_report.py` (Python 3, standard library plus `cryptography`)
- **Runs:** every Monday at 7:43 AM US Eastern, as a scheduled Claude task
- **Covers:** the last complete Monday–Sunday week, compared with the week before
- **Goes to:** Nick plus the board. If a run fails, only Nick is emailed.

## What's in the report

1. **The short version:** 3–4 plain-English bullets (engaged visits, top trip, gym flyer QR visits, Join page).
2. **Headline tiles:** engaged visits, trip & event page views, Join page views, all visitors.
3. **Interest in upcoming trips & events:** views per `/event-…` page for trips that haven't happened yet.
4. **Where visitors came from:** sources grouped into plain English (searches, flyer QR code, payment returns, AI assistants, other sites, direct).
   Visits referred by the old `bocaskiclub.wildapricot.org` address are left out: they're crawlers being forwarded, not members.
5. **What people searched on Google:** from Search Console. Shows a "Coming soon" note until Google has data
   (the site was only verified in Search Console in December 2026), and is left out entirely if the Search Console credentials are missing.
6. **Why the jump isn't real growth:** appears only when fixed rules suggest bot traffic (visits up 50%+, engagement rate down, engaged visits flat).
7. **Suggested next step** and a footnote.

"Engaged visit" = a visit lasting 10+ seconds or viewing 2+ pages. It's the most reliable measure, because bot spikes inflate the raw totals.

## How it connects to Google

### Google Analytics 4

| Item | Value |
| --- | --- |
| Measurement ID on the site | `G-63X2L409L3` (installed through Wild Apricot) |
| GA4 property ID | `336304183` (default in the script; override with `GA_PROPERTY_ID`) |
| Google Cloud project | `boca-ski-club-reports` |
| Service account | `ga-report@boca-ski-club-reports.iam.gserviceaccount.com`, **Viewer** on the GA4 property |

**Gotcha:** Google's GA "Add users" screen rejects newly created service accounts
("This email doesn't match a Google Account"). The access was granted instead with the Admin API's
[`properties.accessBindings.create`](https://developers.google.com/analytics/devguides/config/admin/v1/rest/v1alpha/properties.accessBindings/create)
in the APIs Explorer:

- parent: `properties/336304183`
- body: `{"user": "ga-report@boca-ski-club-reports.iam.gserviceaccount.com", "roles": ["predefinedRoles/viewer"]}`

### Google Search Console

Search Console also rejected the service account, and it has no API for adding users, so the
script reads Search Console **as Nick** through OAuth:

| Item | Value |
| --- | --- |
| Search Console property | `sc-domain:bocaskiclub.com` (Nick is owner) |
| API | Google Search Console API, enabled in `boca-ski-club-reports` |
| OAuth app | "Boca Ski Club Reports", External, **In production** (in Testing mode, refresh tokens expire after 7 days) |
| OAuth client | "Search Console report", type Web application, redirect URI `https://developers.google.com/oauthplayground` |
| Client ID | `267165704212-6au5khqesm3igpabdu90k1vrboluaq6u.apps.googleusercontent.com` (not secret; default in the script) |
| Scope | `https://www.googleapis.com/auth/webmasters.readonly` |

The refresh token was created with the [OAuth Playground](https://developers.google.com/oauthplayground):
gear icon → "Use your own OAuth credentials" (client ID + secret) → scope above → Authorize APIs →
sign in as the Search Console owner (accept the "unverified app" warning via Advanced) →
"Exchange authorization code for tokens" → copy the refresh token.

**If the search section stops appearing**, the refresh token has probably been revoked
(changing Nick's Google password, removing the app's access in Nick's Google account, or 6 months unused).
Repeat the Playground steps and update `GSC_REFRESH_TOKEN`. If the client secret is lost,
add a new one on the client's page in Google Cloud.

## Credentials (environment variables)

These are set in the Claude project's cloud environment: Project settings → Cloud environment → gear → **Environment variables**
(not "Network secrets", which the script can't read). Never commit them or paste them into chat.

| Variable | Required | What it is |
| --- | --- | --- |
| `GA_SERVICE_ACCOUNT_B64` | Yes | The service account's JSON key, base64-encoded (`base64 -i key.json \| pbcopy`). `GA_SERVICE_ACCOUNT_JSON` with the raw JSON also works. |
| `GA_PROPERTY_ID` | No | Defaults to `336304183`. |
| `GSC_CLIENT_SECRET` | For search terms | OAuth client secret. |
| `GSC_REFRESH_TOKEN` | For search terms | Nick's refresh token from the OAuth Playground. |
| `GSC_CLIENT_ID` | No | Defaults to the client ID above. |

New or changed variables only reach **newly started** sessions.

The cloud network allowlist needs nothing extra: `analyticsdata.googleapis.com`, `searchconsole.googleapis.com`
and `oauth2.googleapis.com` are all covered by `*.googleapis.com`.

## The schedule

Scheduled Claude task **"Weekly bocaskiclub.com website report"** in the Boca Ski Club project
(cron `CRON_TZ=America/New_York 43 7 * * 1`, starts a new thread each run). Each run:

1. Runs `python3 ga-report/weekly_report.py --out /tmp/report.html --summary /tmp/summary.txt` from `main`.
2. On failure, emails only Nick ("Website report failed") with the error.
3. Otherwise sends one Gmail message from Nick's account: subject
   "Boca Ski Club website report — week of …", HTML body = `report.html`, plain-text body = `summary.txt`.

Recipients are Nick and the board members, listed in the scheduled task's prompt (kept out of
this public repo on purpose). To change the list, edit that prompt.

## Testing

```bash
# Layout preview with made-up numbers (no credentials needed)
python3 ga-report/weekly_report.py --sample --out /tmp/preview.html

# Real data for the last complete week
python3 ga-report/weekly_report.py --out /tmp/report.html --summary /tmp/summary.txt

# A specific week: --today is any day in the week AFTER the one you want
python3 ga-report/weekly_report.py --today 2026-12-14 --out /tmp/report.html
```

To test the whole thing end to end (credentials as the Monday run sees them, plus email),
create a one-off scheduled task that starts a new session, runs the script, and emails
the result **only to Nick** with a subject starting "[TEST]". A session that's already
open won't see variables added after it started.

## Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| `Missing GA_SERVICE_ACCOUNT_B64` | Variable not set, or added after the session started. |
| `GA API error 403` | Service account lost Viewer access on the GA4 property. Re-add it with the API method above. |
| Search section missing entirely | `GSC_CLIENT_SECRET`/`GSC_REFRESH_TOKEN` not visible, or the token was revoked. Errors print to stderr as `Search Console skipped: …`. |
| "Coming soon" note keeps showing | Search Console still has no data for the week. Check the Performance report in Search Console. |
| Huge visitor jump, Singapore top city | Bot traffic. Watch engaged visits instead. |
