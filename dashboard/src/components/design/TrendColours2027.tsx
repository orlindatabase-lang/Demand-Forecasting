import { useMemo } from "react";
import { Box, Chip, Link, Paper, Stack, Table, TableBody, TableCell, TableHead, TableRow, Typography } from "@mui/material";
import PaletteIcon from "@mui/icons-material/Palette";
import { COLORS, REPORT_HEAD_SX } from "@/theme/colors";
import AboutButton from "@/components/design/AboutButton";
import { STAGE_META } from "@/components/design/TrendBadge";
import { formatNumber } from "@/utils/format";
import type { DesignLifecycleItem } from "@/types";

const MUTED = COLORS.textSecondary;

/*
 * 2027 colour directions from official forecasters (checked 2026-12-28).
 * Static, hand-entered from the public announcements: update when a new report comes out.
 * Swatches are close on-screen matches only; the official code is the reference.
 */

type SourceKey = "wgsn" | "pantone" | "visionxt";

const SOURCES: Record<SourceKey, { name: string; kind: string; published: string; status: "published" | "none"; href: string }> = {
  pantone: {
    name: "Pantone Color Institute",
    kind: "Colour of the Year",
    published: "1 Dec 2026",
    status: "published",
    href: "https://www.pantone.com/color-of-the-year",
  },
  wgsn: {
    name: "WGSN × Coloro",
    kind: "Global colour forecast",
    published: "Apr 2025 (Colour of the Year, S/S 27) · Sep 2025 (A/W 27/28)",
    status: "published",
    href: "https://www.wgsn.com/en/wgsn/press/press-releases/wgsn-and-coloro-reveal-colour-year-2027-luminous-blue-and-s/s-27-key",
  },
  visionxt: {
    name: "VisioNxt – NIFT, Ministry of Textiles",
    kind: "India trend forecast",
    published: "No 2027 India colour report public yet",
    status: "none",
    href: "https://www.nift.ac.in/visionnxt",
  },
};

type Trend = { name: string; code: string; hex: string; source: SourceKey; note?: string };

/** Our seasons in time order, each with the official colours that apply to it. */
const SEASON_GROUPS: { title: string; ours: string; colours: Trend[] }[] = [
  {
    title: "All of 2027",
    ours: "Colours of the Year",
    colours: [
      { name: "Aqua Splash", code: "PANTONE 14-4812", hex: "#6cc4bf", source: "pantone", note: "Blue-green, like open sea water" },
      { name: "Luminous Blue", code: "Coloro 125-28-38", hex: "#2f5db8", source: "wgsn", note: "From occasion wear to everyday" },
    ],
  },
  {
    title: "Feb – Jul 2027",
    ours: "Our S2 (Feb–Apr) + S3 (May–Jul) · WGSN Spring / Summer 2027",
    colours: [
      { name: "Luminous Blue", code: "Coloro 125-28-38", hex: "#2f5db8", source: "wgsn" },
      { name: "Energy Orange", code: "Coloro 018-57-34", hex: "#e8742a", source: "wgsn" },
      { name: "Pop Pink", code: "Coloro 151-73-22", hex: "#f08db8", source: "wgsn" },
      { name: "Meadowland Green", code: "Coloro 050-61-19", hex: "#8db06a", source: "wgsn" },
      { name: "Clay", code: "Coloro 014-60-13", hex: "#c79a88", source: "wgsn", note: "Pink-toned warm neutral" },
    ],
  },
  {
    title: "Aug 2027 – Jan 2028",
    ours: "Our S4 festive (Aug–Diwali) + S1 winter · WGSN Autumn / Winter 2027-28",
    colours: [
      { name: "Russet", code: "Coloro 013-30-24", hex: "#7a3b26", source: "wgsn" },
      { name: "Peaceful Lilac", code: "Coloro 135-78-11", hex: "#c9b8dd", source: "wgsn" },
      { name: "Maize", code: "Coloro 036-65-23", hex: "#d9b44a", source: "wgsn" },
      { name: "Deep Green", code: "Coloro 082-30-14", hex: "#2e4e40", source: "wgsn" },
    ],
  },
];

/**
 * Our catalog colour names in the same colour family as each trend colour.
 * Our colours have names only (no colour codes), so this is a hand-made match by name
 * (2026-12-29). Combined names such as "Butter Yellow (Carrot Pink)" are left out.
 */
const OUR_MATCHES: Record<string, string[]> = {
  "Luminous Blue": ["Royal Blue", "Navy Blue", "Neon Blue", "Denim Blue", "Indigo", "Blue", "Dark Blue", "Mid Blue", "Violet Blue"],
  "Aqua Splash": ["Aqua Blue", "Teal Blue", "Rama", "Dark Rama", "Firozi", "Sea Green", "Tropical Blue", "Peacock Blue", "Mint", "Mint Green", "Aque Green"],
  "Energy Orange": ["Orange", "Neon Orange", "Light Orange", "Dark Orange", "Rust Orange"],
  "Pop Pink": ["Pink", "Rose Pink", "Baby Pink", "Candy Pink", "Hot Pink", "Carrot Pink", "Dark Pink"],
  "Meadowland Green": ["Pista Green", "Pista", "Matcha Green", "Mehendi Green", "Parrot Green", "Apple Green", "Light Green", "Lime Green"],
  Clay: ["Peach", "Light Peach", "Dark Peach", "Onion Pink", "Beige", "Light Beige", "Dark Beige", "Mauve"],
  Russet: ["Rust", "Copper", "Brown", "Chocolate Brown", "Light Brown", "Caramel"],
  "Peaceful Lilac": ["Lavender", "Dark Lavender", "Light Purple", "Dark Mauve"],
  Maize: ["Butter Yellow", "Mustard", "Mustard Yellow", "Light Mustard", "Golden", "Yellow"],
  "Deep Green": ["Bottle Green", "Peacock Green", "Olive Green", "Army Green", "Green"],
};

/** How well a trend colour's family already sells for us (share of the last 4 weeks' pieces). */
const FIT = [
  { min: 5, label: "Strong for us", color: "#15803d", bg: "rgba(21,128,61,0.10)" },
  { min: 2, label: "Some sales", color: "#b45309", bg: "rgba(250,178,25,0.16)" },
  { min: -1, label: "Gap", color: "#dc2626", bg: "rgba(220,38,38,0.08)" },
];
const fitOf = (share: number) => FIT.find((f) => share >= f.min) ?? FIT[FIT.length - 1];
const pct = (v: number) => `${v.toFixed(v >= 1 ? 1 : 2)}%`;

type Match = { trend: string; hex: string; found: DesignLifecycleItem[]; share: number };

function useMatches(colours?: DesignLifecycleItem[]): Map<string, Match> | null {
  return useMemo(() => {
    if (!colours || colours.length === 0) return null;
    const byName = new Map(colours.map((c) => [c.value.trim().toLowerCase(), c]));
    const hex = new Map(SEASON_GROUPS.flatMap((g) => g.colours.map((t) => [t.name, t.hex] as const)));
    return new Map(
      Object.entries(OUR_MATCHES).map(([trend, names]) => {
        const found = names
          .map((n) => byName.get(n.toLowerCase()))
          .filter((c): c is DesignLifecycleItem => !!c)
          .sort((a, b) => b.nowShare - a.nowShare);
        return [trend, { trend, hex: hex.get(trend) ?? "#ccc", found, share: found.reduce((t, c) => t + c.nowShare, 0) }];
      }),
    );
  }, [colours]);
}

function Step({ n, title, hint }: { n: number; title: string; hint?: string }) {
  return (
    <Box sx={{ mb: 1 }}>
      <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
        <Box sx={{ width: 22, height: 22, borderRadius: "50%", bgcolor: "#312c5c", color: "#fff", fontSize: "0.75rem", fontWeight: 800, display: "grid", placeItems: "center", flexShrink: 0 }}>{n}</Box>
        <Typography variant="subtitle2" sx={{ fontWeight: 800 }}>{title}</Typography>
      </Stack>
      {hint && <Typography variant="body2" sx={{ color: MUTED, ml: 3.75 }}>{hint}</Typography>}
    </Box>
  );
}

function FitChip({ share }: { share: number }) {
  const f = fitOf(share);
  return <Chip size="small" label={`${f.label} · ${pct(share)}`} sx={{ height: 20, fontSize: "0.68rem", fontWeight: 700, color: f.color, bgcolor: f.bg }} />;
}

function SwatchCard({ t, match }: { t: Trend; match?: Match }) {
  return (
    <Paper variant="outlined" sx={{ p: 1, width: 210, display: "flex", gap: 1, alignItems: "flex-start" }}>
      <Box sx={{ width: 40, height: 40, borderRadius: 1, bgcolor: t.hex, border: "1px solid rgba(0,0,0,0.12)", flexShrink: 0 }} />
      <Box sx={{ minWidth: 0 }}>
        <Typography variant="body2" sx={{ fontWeight: 800, lineHeight: 1.2 }}>{t.name}</Typography>
        <Typography variant="caption" sx={{ color: MUTED, display: "block" }}>
          {SOURCES[t.source].name.split(" ")[0]} · {t.code}
        </Typography>
        {t.note && <Typography variant="caption" sx={{ color: MUTED, display: "block", fontStyle: "italic" }}>{t.note}</Typography>}
        {match && <Box sx={{ mt: 0.5 }}><FitChip share={match.share} /></Box>}
      </Box>
    </Paper>
  );
}

/** Design Analysis card: official 2027 colour forecasts for women's apparel, matched to our colours. */
export default function TrendColours2027({ colours }: { colours?: DesignLifecycleItem[] }) {
  const matches = useMatches(colours);
  const shareOf = (name: string) => matches?.get(name)?.share ?? -1;
  const ranked = matches ? [...matches.values()].sort((a, b) => b.share - a.share) : [];

  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      {/* Title */}
      <Box sx={{ mb: 2 }}>
        <Stack direction="row" spacing={0.75} sx={{ alignItems: "center" }}>
          <PaletteIcon fontSize="small" sx={{ color: "#2f5db8" }} />
          <Typography variant="subtitle1" sx={{ fontWeight: 800 }}>2027 colours: official forecasts</Typography>
          <AboutButton topic="trendColours" />
        </Stack>
        <Typography variant="body2" sx={{ color: MUTED }}>
          What official forecasters say about 2027 colours, placed on our seasons and checked against what we sell now.
        </Typography>
        {matches && (
          <Stack direction="row" spacing={1} sx={{ mt: 1, flexWrap: "wrap", rowGap: 0.5, alignItems: "center" }}>
            <Typography variant="caption" sx={{ color: MUTED }}>Our fit (share of our last 4 weeks' pieces):</Typography>
            {FIT.map((f, i) => (
              <Chip key={f.label} size="small" label={`${f.label} ${i === 0 ? "≥ 5%" : i === 1 ? "2–5%" : "< 2%"}`} sx={{ height: 20, fontSize: "0.68rem", fontWeight: 700, color: f.color, bgcolor: f.bg }} />
            ))}
          </Stack>
        )}
      </Box>

      <Stack spacing={2.5}>
        {/* 1. Sources */}
        <Box>
          <Step n={1} title="The sources" hint="Newest first. Only published, public forecasts are shown." />
          <Table size="small">
            <TableHead>
              <TableRow sx={{ "& th": REPORT_HEAD_SX }}>
                <TableCell>SOURCE</TableCell>
                <TableCell>WHAT IT IS</TableCell>
                <TableCell>2027 FORECAST</TableCell>
                <TableCell>LINK</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {(["pantone", "wgsn", "visionxt"] as SourceKey[]).map((k) => {
                const s = SOURCES[k];
                return (
                  <TableRow key={k}>
                    <TableCell sx={{ fontWeight: 700 }}>{s.name}</TableCell>
                    <TableCell sx={{ color: MUTED }}>{s.kind}</TableCell>
                    <TableCell>
                      <Chip
                        size="small"
                        label={s.status === "published" ? "Published" : "Not public yet"}
                        sx={{ height: 20, fontSize: "0.68rem", fontWeight: 700, mr: 1, color: s.status === "published" ? "#15803d" : MUTED, bgcolor: s.status === "published" ? "rgba(21,128,61,0.10)" : "rgba(100,116,139,0.10)" }}
                      />
                      <Typography component="span" variant="caption" sx={{ color: MUTED }}>{s.published}</Typography>
                    </TableCell>
                    <TableCell>
                      <Link href={s.href} target="_blank" rel="noopener noreferrer" variant="caption">Open</Link>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </Box>

        {/* 2. Colours by our season */}
        <Box>
          <Step
            n={2}
            title="2027 colours by our season"
            hint={`In time order. Within each season, the colours we already sell most come first. Swatches are close screen matches; use the official code for exact colour.`}
          />
          <Stack spacing={1.5} sx={{ ml: 3.75 }}>
            {SEASON_GROUPS.map((g) => (
              <Box key={g.title}>
                <Typography variant="body2" sx={{ fontWeight: 800 }}>
                  {g.title} <Box component="span" sx={{ color: MUTED, fontWeight: 400 }}>· {g.ours}</Box>
                </Typography>
                <Stack direction="row" sx={{ flexWrap: "wrap", gap: 1, mt: 0.75 }}>
                  {[...g.colours]
                    .sort((a, b) => shareOf(b.name) - shareOf(a.name))
                    .map((t) => <SwatchCard key={`${g.title}-${t.name}`} t={t} match={matches?.get(t.name)} />)}
                </Stack>
              </Box>
            ))}
          </Stack>
        </Box>

        {/* 3. Our matching colours */}
        {matches && (
          <Box>
            <Step
              n={3}
              title="Our colours that match"
              hint="Each 2027 colour with our colours from the same family, sorted by how much we sell now (biggest first). Matched by colour name, as our catalog has no colour codes."
            />
            <Table size="small" sx={{ ml: 3.75, width: "calc(100% - 30px)" }}>
              <TableHead>
                <TableRow sx={{ "& th": REPORT_HEAD_SX }}>
                  <TableCell>2027 COLOUR</TableCell>
                  <TableCell>OUR COLOURS</TableCell>
                  <TableCell align="right">PIECES (LAST 4 WEEKS)</TableCell>
                  <TableCell align="right">DESIGNS SELLING</TableCell>
                  <TableCell>TRENDING</TableCell>
                  <TableCell>IN TREND</TableCell>
                  <TableCell>FADING / OUT OF TREND</TableCell>
                  <TableCell>NOT SELLING NOW</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {ranked.map((r) => {
                  const selling = r.found.filter((c) => c.nowShare > 0);
                  const names = (list: DesignLifecycleItem[]) => (list.length ? list.map((c) => c.value).join(", ") : "—");
                  const pieces = selling.reduce((t, c) => t + (c.realNowUnits ?? c.nowUnits), 0);
                  const designs = selling.reduce((t, c) => t + c.activeStyles, 0);
                  return (
                    <TableRow key={r.trend} hover sx={{ verticalAlign: "top" }}>
                      <TableCell sx={{ whiteSpace: "nowrap" }}>
                        <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
                          <Box sx={{ width: 18, height: 18, borderRadius: 0.5, bgcolor: r.hex, border: "1px solid rgba(0,0,0,0.12)" }} />
                          <Typography variant="body2" sx={{ fontWeight: 700 }}>{r.trend}</Typography>
                        </Stack>
                      </TableCell>
                      <TableCell>
                        {selling.length === 0
                          ? <Typography variant="body2" sx={{ color: MUTED, fontStyle: "italic" }}>None selling now</Typography>
                          : selling.map((c, i) => (
                              <Box component="span" key={c.value}>
                                <Box component="span" sx={{ fontWeight: 700 }}>{c.value}</Box>
                                {i < selling.length - 1 && ", "}
                              </Box>
                            ))}
                      </TableCell>
                      <TableCell align="right" sx={{ fontWeight: 700, fontVariantNumeric: "tabular-nums" }}>{formatNumber(pieces)}</TableCell>
                      <TableCell align="right" sx={{ fontVariantNumeric: "tabular-nums" }}>{formatNumber(designs)}</TableCell>
                      <TableCell sx={{ color: STAGE_META.trending.color, fontWeight: 600 }}>{names(selling.filter((c) => c.stage === "trending"))}</TableCell>
                      <TableCell>{names(selling.filter((c) => c.stage === "steady"))}</TableCell>
                      <TableCell sx={{ color: STAGE_META.fading.color }}>{names(selling.filter((c) => c.stage === "fading" || c.stage === "out"))}</TableCell>
                      <TableCell sx={{ color: MUTED, fontSize: "0.78rem" }}>{names(r.found.filter((c) => c.nowShare <= 0))}</TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </Box>
        )}
      </Stack>
    </Paper>
  );
}
