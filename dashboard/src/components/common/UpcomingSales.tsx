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
  const allEstimated = sales.every((s) => s.status === "estimated");
  const weddings = weddingDays.filter((w) => !month || w.month === month);
  const hasMyntraPlan = sales.some((s) => s.status === "provisional");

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
              <TableCell sx={{ width: 230 }}>DATE</TableCell>
              {isSale && <TableCell sx={{ width: 120 }}>PLATFORM</TableCell>}
              <TableCell>{isSale ? "SALE EVENT" : "FESTIVAL"}</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.length === 0 && (
              <TableRow>
                <TableCell colSpan={isSale ? 3 : 2} sx={{ color: MUTED }}>
                  {isSale ? "No sale for this platform in this month." : "No festival in this month."}
                </TableCell>
              </TableRow>
            )}
            {rows.map((s) => (
              <TableRow key={`${s.name}-${s.start}`} hover>
                <TableCell sx={{ whiteSpace: "nowrap", fontVariantNumeric: "tabular-nums" }}>
                  {day(s.start)}{s.days > 1 ? ` – ${day(s.end, true)}` : `, ${utc(s.start).getUTCFullYear()}`}
                  <Box component="span" sx={{ color: MUTED }}> · {s.days} day{s.days === 1 ? "" : "s"}</Box>
                  {!allEstimated && s.status === "estimated" && <Box component="span" sx={{ color: MUTED }}> (est.)</Box>}
                  {s.status === "provisional" && <Box component="span" sx={{ color: MUTED }}> (Myntra plan)</Box>}
                </TableCell>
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
      {allEstimated && (
        <Typography variant="caption" sx={{ color: MUTED, display: "block", mt: 0.75 }}>
          {isSale ? "All dates are estimated from past years; platforms have not announced them yet." : "All dates are estimated."}
        </Typography>
      )}
      {!allEstimated && (hasMyntraPlan || sales.some((s) => s.status === "estimated")) && (
        <Typography variant="caption" sx={{ color: MUTED, display: "block", mt: 0.75 }}>
          {hasMyntraPlan ? "Myntra dates are from Myntra's provisional 2027 calendar. " : ""}
          {isSale ? "(est.) = estimated from past years; the platform has not announced it yet." : "(est.) = estimated date."}
        </Typography>
      )}
      {weddings.length > 0 && (
        <Box sx={{ mt: 1.25 }}>
          <Typography variant="caption" sx={{ fontWeight: 700, letterSpacing: 0.5, color: "text.secondary", fontSize: "0.68rem" }}>
            WEDDING DAYS PER MONTH
          </Typography>
          <Box sx={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(170px, 1fr))", columnGap: 2, rowGap: 0.25, mt: 0.5 }}>
            {weddings.map((w) => (
              <Typography key={w.month} sx={{ fontSize: "0.8rem", fontVariantNumeric: "tabular-nums", color: w.days ? "text.primary" : MUTED }}>
                {monthLabel(w.month)}: <b>{w.days}</b> wedding day{w.days === 1 ? "" : "s"}
              </Typography>
            ))}
          </Box>
        </Box>
      )}
    </Paper>
  );
}
