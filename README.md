# boca-snow-report
Daily snow report for bocaskiclub.com/snow-report.

- `src/update.ts` builds `docs/snow.json` (page data).
- `src/changes.ts` builds `docs/changes.json`: last-24h snow and how the forecast moved versus the previous day. It keeps one compact snapshot per day in `docs/history/` (last 21 days) to compare against. A scheduled Claude task reads it each morning and emails a short "what changed" report.

## Weekly website report

`ga-report/` holds the weekly Google Analytics + Search Console report emailed to the board. See [ga-report/README.md](ga-report/README.md).
