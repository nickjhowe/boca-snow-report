// Builds docs/changes.json: what changed at each resort since the previous day's report.
// Run after update.ts: node src/changes.ts
//
// Keeps one compact snapshot per day (Eastern date) in docs/history/YYYY-MM-DD.json, so the
// forecast can be compared with what yesterday's forecast said for the same dates.
// Snowfall figures are in inches. Forecast snow uses the summit forecast, like the page.

import { readFile, writeFile, mkdir, readdir, unlink } from "node:fs/promises";

const DOCS = new URL("../docs/", import.meta.url);
const HISTORY = new URL("history/", DOCS);
const KEEP_DAYS = 21;
const SHORT_DAYS = 3; // short-term outlook: today + next 2 days
const WEEK_DAYS = 7;
const NOTABLE_IN = 1; // a single day's forecast moving by at least this much is called out

const CM_TO_IN = 1 / 2.54;
const inch = (cm: number | null | undefined) => (cm == null ? null : Math.round(cm * CM_TO_IN * 10) / 10);
const sum = (xs: (number | null | undefined)[]) => xs.reduce<number>((a, x) => a + (x ?? 0), 0);

function easternDate(d = new Date()) {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York" }).format(d); // YYYY-MM-DD
}
function addDays(iso: string, n: number) {
  const d = new Date(iso + "T00:00:00Z");
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}
function weekday(iso: string) {
  return new Date(iso + "T12:00:00Z").toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", timeZone: "UTC" });
}

/** The few fields the daily comparison needs, per trip. */
function snapshot(snow: any) {
  return {
    generatedAt: snow.generatedAt,
    trips: snow.trips.map((t: any) => {
      const r = t.resortReport ?? {}, o = t.observed ?? {}, f = t.forecast ?? {};
      return {
        id: t.id, resort: t.resort, start: t.start, end: t.end,
        resort24hCm: r.stale ? null : r.newSnow24hCm ?? null,
        resortUpdated: r.updated ?? null,
        resortOpen: r.isOpen ?? null,
        depthCm: r.depthCm ?? null,
        liftsOpen: r.liftsOpen ?? null, liftsTotal: r.liftsTotal ?? null,
        runsOpen: r.runsOpen ?? null, runsTotal: r.runsTotal ?? null,
        station24hCm: o.stale ? null : o.newSnow24hCm ?? null,
        stationAsOf: o.asOf ?? null,
        pctOfMedian: o.pctOfMedian ?? null,
        today: f.today ?? null,
        forecast: (f.days ?? []).map((d: any) => ({ date: d.date, cm: d.summitSnowCm ?? d.snowCm ?? 0 })),
        typicalTripCm: t.climatology?.avgCm ?? null,
      };
    }),
  };
}

type Snap = ReturnType<typeof snapshot>;
type TripSnap = Snap["trips"][number];

function windowTotal(t: TripSnap, from: string, to: string) {
  const days = t.forecast.filter((d) => d.date >= from && d.date <= to);
  return { days: days.length, cm: sum(days.map((d) => d.cm)) };
}

function compare(now: TripSnap, prev: TripSnap | undefined) {
  const today = now.today ?? easternDate();
  const ranges = {
    short: [today, addDays(today, SHORT_DAYS - 1)],
    week: [today, addDays(today, WEEK_DAYS - 1)],
    long: [addDays(today, WEEK_DAYS), addDays(today, 15)],
  } as const;

  const outlook = (name: keyof typeof ranges) => {
    const [from, to] = ranges[name];
    const cur = windowTotal(now, from, to);
    // Compare only dates both forecasts cover, so a longer horizon today isn't counted as "more snow".
    const prevDates = new Set(prev?.forecast.map((d) => d.date) ?? []);
    const shared = now.forecast.filter((d) => d.date >= from && d.date <= to && prevDates.has(d.date));
    const nowShared = sum(shared.map((d) => d.cm));
    const prevShared = sum(shared.map((d) => prev!.forecast.find((p) => p.date === d.date)!.cm));
    return {
      from, to,
      totalIn: inch(cur.cm),
      comparedDays: shared.length,
      yesterdaySaidIn: shared.length ? inch(prevShared) : null,
      changeIn: shared.length ? inch(nowShared - prevShared) : null,
    };
  };

  const notableDays = prev
    ? now.forecast
        .map((d) => {
          const p = prev.forecast.find((x) => x.date === d.date);
          return p ? { date: d.date, label: weekday(d.date), nowIn: inch(d.cm)!, wasIn: inch(p.cm)!, changeIn: inch(d.cm - p.cm)! } : null;
        })
        .filter((x): x is NonNullable<typeof x> => !!x && Math.abs(x.changeIn) >= NOTABLE_IN)
    : [];

  // Last 24h: the resort's own report once it is open, otherwise the nearby station.
  const useResort = now.resortOpen && now.resort24hCm != null;
  const trip = windowTotal(now, now.start, now.end);
  const prevTrip = prev ? windowTotal(prev, now.start, now.end) : null;

  return {
    id: now.id,
    resort: now.resort,
    tripStart: now.start,
    tripEnd: now.end,
    daysToGo: Math.round((Date.parse(now.start) - Date.parse(easternDate())) / 86400000),
    last24h: {
      newSnowIn: inch(useResort ? now.resort24hCm : now.station24hCm),
      source: useResort ? `resort report (${now.resortUpdated ?? "date unknown"})` : `station (${now.stationAsOf ?? "date unknown"})`,
      baseIn: inch(now.depthCm),
      baseChangeIn: prev && now.depthCm != null && prev.depthCm != null ? inch(now.depthCm - prev.depthCm) : null,
      liftsOpen: now.liftsOpen, liftsTotal: now.liftsTotal,
      liftsChange: prev && now.liftsOpen != null && prev.liftsOpen != null ? now.liftsOpen - prev.liftsOpen : null,
      runsOpen: now.runsOpen, runsTotal: now.runsTotal,
      runsChange: prev && now.runsOpen != null && prev.runsOpen != null ? now.runsOpen - prev.runsOpen : null,
      pctOfMedian: now.pctOfMedian,
    },
    forecast: {
      next3Days: outlook("short"),
      next7Days: outlook("week"),
      days8to16: outlook("long"),
      notableDays,
      tripWindow: trip.days
        ? { daysInRange: trip.days, totalIn: inch(trip.cm), changeIn: prevTrip?.days ? inch(trip.cm - prevTrip.cm) : null, typicalIn: inch(now.typicalTripCm) }
        : null,
      daily: now.forecast.map((d) => ({ date: d.date, in: inch(d.cm) })),
    },
  };
}

async function main() {
  const snow = JSON.parse(await readFile(new URL("snow.json", DOCS), "utf8"));
  const snap = snapshot(snow);
  const today = easternDate(new Date(snow.generatedAt));

  await mkdir(HISTORY, { recursive: true });
  const files = (await readdir(HISTORY)).filter((f) => /^\d{4}-\d\d-\d\d\.json$/.test(f)).sort();
  const prevFile = [...files].reverse().find((f) => f.slice(0, 10) < today);
  const prev: Snap | null = prevFile ? JSON.parse(await readFile(new URL(prevFile, HISTORY), "utf8")) : null;

  // Today's snapshot (overwritten by later runs the same day, so it ends as the day's last report)
  await writeFile(new URL(`${today}.json`, HISTORY), JSON.stringify(snap) + "\n");
  for (const f of files) if (f.slice(0, 10) < addDays(today, -KEEP_DAYS)) await unlink(new URL(f, HISTORY));

  const out = {
    generatedAt: snow.generatedAt,
    comparedWith: prev?.generatedAt ?? null,
    note: "Snow in inches. Forecast changes compare the same dates in today's and the previous day's forecast (summit elevation).",
    errors: snow.errors ?? [],
    trips: snap.trips.map((t) => compare(t, prev?.trips.find((p) => p.id === t.id))),
  };
  await writeFile(new URL("changes.json", DOCS), JSON.stringify(out, null, 2) + "\n");
  console.log(`Wrote changes.json (compared with ${prevFile ?? "nothing yet"})`);
}

main().catch((e) => { console.error(e); process.exit(1); });
