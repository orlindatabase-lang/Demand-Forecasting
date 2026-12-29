import { Fragment, useMemo, useState } from "react";
import { Box, FormControl, InputLabel, MenuItem, Paper, Select, Stack, Table, TableBody, TableCell, TableHead, TableRow, Typography } from "@mui/material";
import { COLORS, REPORT_HEAD_SX } from "@/theme/colors";
import type { UpcomingSaleItem } from "@/types";

const MUTED = COLORS.textSecondary;
// Table grid lines: every cell boxed; a heavier line under the header.
const GRID = "#cfd6df";
const GRID_HEAD = "#9aa5b4";
// Number columns: centred, same-width digits.
const NUM_CELL = { fontVariantNumeric: "tabular-nums", fontWeight: 600 } as const;
const PLATFORM_ORDER = ["Amazon", "Flipkart", "Myntra", "Meesho", "Shopify"];

function utc(iso: string): Date {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d));
}
function monthShort(key: string): string {
  return utc(`${key}-01`).toLocaleDateString("en-GB", { month: "short", timeZone: "UTC" });
}
interface MonthEvent { platform: string; name: string; dates: string }
interface MonthRow { month: string; events: MonthEvent[]; newEvents: number; saleDays: number }

/** The sale table as one row per month, like the stock-planning sheet:
 * "Right to Fashion, 9–18 Jan" / "Birthday Blast continues, 1–8 Mar"; New
 * events = sales starting that month; Sale days = days in the month with a
 * sale (a day with two sales counts once). With all platforms the platform
 * is put in front of each name. */
function monthRows(sales: UpcomingSaleItem[], withPlatform: boolean): MonthRow[] {
  const by = new Map<string, { events: MonthEvent[]; newEvents: number; days: Set<string> }>();
  const iso = (d: Date) => d.toISOString().slice(0, 10);
  for (const s of sales) {
    const end = utc(s.end);
    let cur = utc(s.start);
    let first = true;
    while (cur <= end) {
      const key = iso(cur).slice(0, 7);
      const monthEnd = new Date(Date.UTC(cur.getUTCFullYear(), cur.getUTCMonth() + 1, 0));
      const segEnd = monthEnd < end ? monthEnd : end;
      const row = by.get(key) ?? { events: [], newEvents: 0, days: new Set<string>() };
      const mon = monthShort(key);
      const a = cur.getUTCDate(), b = segEnd.getUTCDate();
      row.events.push({
        platform: withPlatform ? s.platform : "", name: `${saleName(s)}${first ? "" : " (continues)"}`,
        dates: a === b ? `${a} ${mon}` : `${a}–${b} ${mon}`,
      });
      if (first) row.newEvents += 1;
      for (let d = new Date(cur); d <= segEnd; d.setUTCDate(d.getUTCDate() + 1)) row.days.add(iso(d));
      by.set(key, row);
      cur = new Date(Date.UTC(cur.getUTCFullYear(), cur.getUTCMonth() + 1, 1));
      first = false;
    }
  }
  return [...by.entries()].sort(([x], [y]) => x.localeCompare(y))
    .map(([month, r]) => ({ month, events: r.events, newEvents: r.newEvents, saleDays: r.days.size }));
}

/** The sheet's festivals per month as table rows: "Eid al-Fitr 10 Mar (approx.)"
 * -> name "Eid al-Fitr", dates "10 Mar (approx.)". */
function sheetFestivalRows(weddingDays: { month: string; festivalNames?: string[] }[]): MonthRow[] {
  return weddingDays.map((w) => {
    const events = (w.festivalNames ?? []).map((f) => {
      const m = /^(.*?)\s+(\d{1,2} [A-Za-z]{3}(?:\s*\(approx\.\))?)$/.exec(f.trim());
      return { platform: "", name: m ? m[1] : f, dates: m ? m[2] : "" };
    });
    return { month: w.month, events, newEvents: events.length, saleDays: 0 };
  });
}

/** "2027-01" -> "Jan-27" */
function monthCode(key: string): string {
  return `${monthShort(key)}-${key.slice(2, 4)}`;
}

function monthLabel(key: string): string {
  return utc(`${key}-01`).toLocaleDateString("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });
}
/** "Amazon Republic Day Sale" -> "Republic Day Sale" (the platform has its own column). */
function saleName(s: UpcomingSaleItem): string {
  return s.name.toLowerCase().startsWith(s.platform.toLowerCase() + " ") ? s.name.slice(s.platform.length + 1) : s.name;
}

/** Weekly Sales Report: every platform sale in the next 12 months as a plain
 * Month | Planned events | New | Sale days | Festivals | Weddings table (from the
 * stock-planning sheet) with Platform / Month dropdown filters (2026-12-29,
 * user-requested). kind="festival": the same for festivals, as
 * Date | Festival with only the Month filter. */
export default function UpcomingSales({
  sales, weddingDays = [], kind = "sale",
}: { sales: UpcomingSaleItem[]; weddingDays?: { month: string; days: number; festivals?: number; festivalNames?: string[] }[]; kind?: "sale" | "festival" }) {
  const isSale = kind === "sale";
  const [platform, setPlatform] = useState("");
  const [month, setMonth] = useState("");
  const [openFest, setOpenFest] = useState<Set<string>>(new Set());   // months whose festival list is open
  const toggleFest = (m: string) => setOpenFest((o) => {
    const n = new Set(o);
    if (n.has(m)) n.delete(m); else n.add(m);
    return n;
  });
  const monthOf = (s: UpcomingSaleItem) => s.start.slice(0, 7);
  const platforms = useMemo(
    () => [...new Set(sales.map((s) => s.platform))].sort(
      (a, b) => (PLATFORM_ORDER.indexOf(a) + 1 || 99) - (PLATFORM_ORDER.indexOf(b) + 1 || 99)),
    [sales],
  );
  // Festival window: the same source as the sale table's Festivals column -
  // the stock-planning sheet's festivals per month (weddingDays.festivalNames).
  const byMonth = useMemo(
    () => (isSale
      ? monthRows([...sales].filter((s) => !platform || s.platform === platform)
        .sort((a, b) => a.start.localeCompare(b.start)
          || (PLATFORM_ORDER.indexOf(a.platform) + 1 || 99) - (PLATFORM_ORDER.indexOf(b.platform) + 1 || 99)), !platform)
      : sheetFestivalRows(weddingDays)),
    [sales, platform, isSale, weddingDays],
  );
  const months = useMemo(
    () => (isSale ? monthRows(sales, false).map((r) => r.month) : weddingDays.map((w) => w.month)),
    [sales, isSale, weddingDays],
  );
  const festivalTotal = weddingDays.reduce((n, w) => n + (w.festivalNames?.length ?? 0), 0);
  // Months with a sale, plus months that have only weddings / festivals.
  const wedOf = new Map(weddingDays.map((w) => [w.month, w]));
  const allRows: MonthRow[] = [...byMonth, ...weddingDays.filter((w) => !byMonth.some((r) => r.month === w.month))
    .map((w) => ({ month: w.month, events: [], newEvents: 0, saleDays: 0 }))]
    .sort((a, b) => a.month.localeCompare(b.month));
  const shownMonths = allRows.filter((r) => !month || r.month === month);
  const hasOccasions = weddingDays.length > 0;
  const showPlatform = isSale && !platform;   // one platform picked: its name in every row adds nothing
  const nCols = 3 + (showPlatform ? 1 : 0) + (isSale ? 2 : 1) + (hasOccasions ? (isSale ? 2 : 1) : 0);
  const rows = useMemo(
    () => [...sales]
      .filter((s) => (!platform || s.platform === platform) && (!month || monthOf(s) === month))
      .sort((a, b) => a.start.localeCompare(b.start)
        || (PLATFORM_ORDER.indexOf(a.platform) + 1 || 99) - (PLATFORM_ORDER.indexOf(b.platform) + 1 || 99)),
    [sales, platform, month],
  );
  if (isSale ? sales.length === 0 : weddingDays.length === 0) return null;

  return (
    <Paper variant="outlined" sx={{ px: 2, py: 1.25, mb: 1.5, borderColor: COLORS.border, borderRadius: "10px" }}>
      <Stack direction="row" spacing={1} sx={{ alignItems: "center", mb: 0.75 }}>
        <Typography variant="caption" sx={{ fontWeight: 700, letterSpacing: 0.5, color: "text.secondary", fontSize: "0.68rem", flex: 1 }}>
          {isSale
            ? `UPCOMING SALES · NEXT 12 MONTHS (${rows.length === sales.length ? sales.length : `${rows.length} of ${sales.length}`})`
            : `UPCOMING FESTIVALS · NEXT 12 MONTHS (${festivalTotal})`}
        </Typography>
        {isSale && (
          <FormControl size="small" sx={{ minWidth: 150 }}>
            <InputLabel id="upcoming-platform-label">Platform</InputLabel>
            <Select labelId="upcoming-platform-label" label="Platform" value={platform} onChange={(e) => setPlatform(e.target.value)}>
              <MenuItem value="">All platforms</MenuItem>
              {platforms.map((p) => <MenuItem key={p} value={p}>{p}</MenuItem>)}
            </Select>
          </FormControl>
        )}
        <FormControl size="small" sx={{ minWidth: 170 }}>
          <InputLabel id="upcoming-month-label">Month</InputLabel>
          <Select labelId="upcoming-month-label" label="Month" value={month} onChange={(e) => setMonth(e.target.value)}>
            <MenuItem value="">All months</MenuItem>
            {months.map((m) => <MenuItem key={m} value={m}>{monthLabel(m)}</MenuItem>)}
          </Select>
        </FormControl>
      </Stack>
      <Box sx={{ maxHeight: 400, overflowY: "auto" }}>
        <Table
          size="small"
          stickyHeader
          sx={{
            borderCollapse: "collapse",
            border: `1px solid ${GRID}`,
            "& td, & th": { py: 0.6, px: 1.25, fontSize: "0.8rem", verticalAlign: "middle", border: `1px solid ${GRID}` },
            "& th": { whiteSpace: "nowrap", boxShadow: `inset 0 -2px 0 ${GRID_HEAD}` },
          }}
        >
          <TableHead>
            <TableRow sx={{ "& th": REPORT_HEAD_SX }}>
              <TableCell sx={{ width: 72 }}>MONTH</TableCell>
              {showPlatform && <TableCell sx={{ width: 90 }}>PLATFORM</TableCell>}
              <TableCell>{isSale ? "SALE EVENT" : "FESTIVAL"}</TableCell>
              <TableCell sx={{ width: 90 }}>{isSale ? "DATES" : "DATE"}</TableCell>
              {isSale && <TableCell align="center" sx={{ width: 60 }}>NEW</TableCell>}
              {isSale && <TableCell align="center" sx={{ width: 80 }}>SALE DAYS</TableCell>}
              {(hasOccasions || !isSale) && <TableCell align="center" sx={{ width: 84 }}>{isSale ? "FESTIVALS" : "COUNT"}</TableCell>}
              {hasOccasions && <TableCell align="center" sx={{ width: 84 }}>WEDDINGS</TableCell>}
            </TableRow>
          </TableHead>
          <TableBody>
            {shownMonths.length === 0 && (
              <TableRow>
                <TableCell colSpan={nCols} sx={{ color: MUTED }}>{isSale ? "No sale for this platform in this month." : "No festival in this month."}</TableCell>
              </TableRow>
            )}
            {shownMonths.map((r, idx) => {
              const occ = wedOf.get(r.month);
              const names = occ?.festivalNames ?? [];
              const showFest = isSale && names.length > 0 && (!!month || openFest.has(r.month));   // a picked month opens on its own
              const events = r.events.length ? r.events : [null];
              const span = events.length;
              const bg = idx % 2 ? "#fafbfc" : COLORS.bgWhite;
              return (
                <Fragment key={r.month}>
                  {events.map((e, i) => (
                    <TableRow key={i} sx={{ "& td": { bgcolor: bg } }}>
                      {i === 0 && <TableCell rowSpan={span} sx={{ whiteSpace: "nowrap", fontWeight: 700, verticalAlign: "top !important" }}>{monthCode(r.month)}</TableCell>}
                      {showPlatform && <TableCell sx={{ fontWeight: 600 }}>{e?.platform ?? ""}</TableCell>}
                      <TableCell sx={{ color: e ? "text.primary" : MUTED }}>{e ? e.name : "—"}</TableCell>
                      <TableCell sx={{ whiteSpace: "nowrap", fontVariantNumeric: "tabular-nums", color: e ? "text.primary" : MUTED }}>{e ? e.dates : "—"}</TableCell>
                      {i === 0 && isSale && <TableCell rowSpan={span} align="center" sx={NUM_CELL}>{r.newEvents}</TableCell>}
                      {i === 0 && isSale && <TableCell rowSpan={span} align="center" sx={NUM_CELL}>{r.saleDays}</TableCell>}
                      {i === 0 && !isSale && <TableCell rowSpan={span} align="center" sx={NUM_CELL}>{r.newEvents}</TableCell>}
                      {i === 0 && isSale && hasOccasions && (
                        <TableCell
                          rowSpan={span}
                          align="center"
                          sx={{ ...NUM_CELL, ...(names.length > 0 && { cursor: "pointer", color: COLORS.infoText, textDecoration: "underline dotted", "&:hover": { bgcolor: "#eef4ff" } }) }}
                          {...(names.length > 0 && {
                            role: "button", tabIndex: 0, title: "Show the festivals in this month",
                            onClick: () => toggleFest(r.month),
                            onKeyDown: (ev: React.KeyboardEvent) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); toggleFest(r.month); } },
                          })}
                        >
                          {occ?.festivals ?? "—"}
                        </TableCell>
                      )}
                      {i === 0 && hasOccasions && <TableCell rowSpan={span} align="center" sx={NUM_CELL}>{occ?.days ?? "—"}</TableCell>}
                    </TableRow>
                  ))}
                  {showFest && (
                    <TableRow>
                      <TableCell colSpan={nCols} sx={{ bgcolor: "#f5f8ff" }}>
                        <Box component="span" sx={{ fontWeight: 700, mr: 1 }}>Festivals in {monthLabel(r.month)}:</Box>
                        {names.join(" · ")}
                      </TableCell>
                    </TableRow>
                  )}
                </Fragment>
              );
            })}
          </TableBody>
        </Table>
      </Box>
    </Paper>
  );
}
