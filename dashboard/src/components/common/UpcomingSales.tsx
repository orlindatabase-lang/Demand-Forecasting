import { useMemo, useState } from "react";
import { Box, FormControl, InputLabel, MenuItem, Paper, Select, Stack, Table, TableBody, TableCell, TableHead, TableRow, Typography } from "@mui/material";
import { COLORS, REPORT_HEAD_SX } from "@/theme/colors";
import type { UpcomingSaleItem } from "@/types";

const MUTED = COLORS.textSecondary;
const PLATFORM_ORDER = ["Amazon", "Flipkart", "Myntra", "Meesho", "Shopify"];

function utc(iso: string): Date {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d));
}
function day(iso: string, year = false): string {
  return utc(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", ...(year ? { year: "numeric" } : {}), timeZone: "UTC" });
}
/** "9 – 18 Jan 2027", "27 Feb – 8 Mar 2027", "15 Jan 2027" */
function range(s: UpcomingSaleItem): string {
  const a = utc(s.start), b = utc(s.end);
  if (s.days <= 1) return day(s.start, true);
  if (a.getUTCFullYear() !== b.getUTCFullYear()) return `${day(s.start, true)} – ${day(s.end, true)}`;
  if (a.getUTCMonth() === b.getUTCMonth()) return `${a.getUTCDate()} – ${day(s.end, true)}`;
  return `${day(s.start)} – ${day(s.end, true)}`;
}
function monthShort(key: string): string {
  return utc(`${key}-01`).toLocaleDateString("en-GB", { month: "short", timeZone: "UTC" });
}
function monthLabel(key: string): string {
  return utc(`${key}-01`).toLocaleDateString("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });
}
/** "Amazon Republic Day Sale" -> "Republic Day Sale" (the platform has its own column). */
function saleName(s: UpcomingSaleItem): string {
  return s.name.toLowerCase().startsWith(s.platform.toLowerCase() + " ") ? s.name.slice(s.platform.length + 1) : s.name;
}

/** Weekly Sales Report: every platform sale in the next 12 months as a plain
 * Date | Platform | Sale Event table with Platform / Month dropdown filters
 * (2026-12-29, user-requested). kind="festival": the same for festivals, as
 * Date | Festival with only the Month filter. */
export default function UpcomingSales({
  sales, weddingDays = [], kind = "sale",
}: { sales: UpcomingSaleItem[]; weddingDays?: { month: string; days: number }[]; kind?: "sale" | "festival" }) {
  const isSale = kind === "sale";
  const [platform, setPlatform] = useState("");
  const [month, setMonth] = useState("");
  const monthOf = (s: UpcomingSaleItem) => s.start.slice(0, 7);
  const platforms = useMemo(
    () => [...new Set(sales.map((s) => s.platform))].sort(
      (a, b) => (PLATFORM_ORDER.indexOf(a) + 1 || 99) - (PLATFORM_ORDER.indexOf(b) + 1 || 99)),
    [sales],
  );
  const months = useMemo(() => [...new Set(sales.map(monthOf))].sort(), [sales]);
  const rows = useMemo(
    () => [...sales]
      .filter((s) => (!platform || s.platform === platform) && (!month || monthOf(s) === month))
      .sort((a, b) => a.start.localeCompare(b.start)
        || (PLATFORM_ORDER.indexOf(a.platform) + 1 || 99) - (PLATFORM_ORDER.indexOf(b.platform) + 1 || 99)),
    [sales, platform, month],
  );
  if (sales.length === 0) return null;
  const weddings = weddingDays.filter((w) => !month || w.month === month);

  return (
    <Paper variant="outlined" sx={{ px: 2, py: 1.25, mb: 1.5, borderColor: COLORS.border, borderRadius: "10px" }}>
      <Stack direction="row" spacing={1} sx={{ alignItems: "center", mb: 0.75 }}>
        <Typography variant="caption" sx={{ fontWeight: 700, letterSpacing: 0.5, color: "text.secondary", fontSize: "0.68rem", flex: 1 }}>
          {isSale ? "UPCOMING SALES" : "UPCOMING FESTIVALS"} · NEXT 12 MONTHS ({rows.length === sales.length ? sales.length : `${rows.length} of ${sales.length}`})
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
      <Box sx={{ maxHeight: 320, overflowY: "auto" }}>
        <Table size="small" stickyHeader sx={{ "& td, & th": { py: 0.5, fontSize: "0.8rem" } }}>
          <TableHead>
            <TableRow sx={{ "& th": REPORT_HEAD_SX }}>
              <TableCell sx={{ width: 190 }}>DATE</TableCell>
              <TableCell align="right" sx={{ width: 60 }}>DAYS</TableCell>
              {isSale && <TableCell sx={{ width: 120 }}>PLATFORM</TableCell>}
              <TableCell>{isSale ? "SALE EVENT" : "FESTIVAL"}</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.length === 0 && (
              <TableRow>
                <TableCell colSpan={isSale ? 4 : 3} sx={{ color: MUTED }}>
                  {isSale ? "No sale for this platform in this month." : "No festival in this month."}
                </TableCell>
              </TableRow>
            )}
            {rows.map((s) => (
              <TableRow key={`${s.name}-${s.start}`} hover>
                <TableCell sx={{ whiteSpace: "nowrap", fontVariantNumeric: "tabular-nums" }}>{range(s)}</TableCell>
                <TableCell align="right" sx={{ color: MUTED, fontVariantNumeric: "tabular-nums" }}>{s.days}</TableCell>
                {isSale && <TableCell sx={{ fontWeight: 700 }}>{s.platform}</TableCell>}
                <TableCell>
                  {saleName(s)}
                  {s.running && <Box component="span" sx={{ ml: 0.75, fontSize: "0.72rem", fontWeight: 700, color: "#15803d" }}>on now</Box>}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Box>
      {weddings.length > 0 && (
        <Box sx={{ mt: 1.5 }}>
          <Typography variant="caption" sx={{ fontWeight: 700, letterSpacing: 0.5, color: "text.secondary", fontSize: "0.68rem" }}>
            WEDDING DAYS PER MONTH · {[...new Set(weddings.map((w) => w.month.slice(0, 4)))].join("–")}
          </Typography>
          <Table size="small" sx={{ mt: 0.5, tableLayout: "fixed", "& td, & th": { py: 0.4, px: 0.5, fontSize: "0.78rem", textAlign: "center" } }}>
            <TableHead>
              <TableRow sx={{ "& th": REPORT_HEAD_SX }}>
                {weddings.map((w) => <TableCell key={w.month}>{monthShort(w.month).toUpperCase()}</TableCell>)}
              </TableRow>
            </TableHead>
            <TableBody>
              <TableRow>
                {weddings.map((w) => (
                  <TableCell key={w.month} sx={{ fontWeight: w.days ? 700 : 400, color: w.days ? "text.primary" : MUTED, fontVariantNumeric: "tabular-nums" }}>
                    {w.days || "–"}
                  </TableCell>
                ))}
              </TableRow>
            </TableBody>
          </Table>
        </Box>
      )}
    </Paper>
  );
}
