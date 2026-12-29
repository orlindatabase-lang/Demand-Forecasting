import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";
import {
  Box,
  Chip,
  CircularProgress,
  Fab,
  IconButton,
  Paper,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import ChatIcon from "@mui/icons-material/ChatBubbleOutlineOutlined";
import CloseIcon from "@mui/icons-material/Close";
import SendIcon from "@mui/icons-material/Send";
import RestartAltIcon from "@mui/icons-material/RestartAlt";
import { apiPostJson } from "@/services/api";
import { COLORS, REPORT } from "@/theme/colors";

const ACCENT = REPORT.actual;
const MUTED = COLORS.textSecondary;
const HISTORY_TURNS = 10; // earlier messages sent back with each question

type Msg = { role: "user" | "model"; text: string; error?: boolean };

const STARTERS = [
  "Which sub categories sold the most in the last 4 weeks?",
  "What should we design for next season?",
  "Which colours are trending right now?",
  "Which styles need the most production?",
];

/* ---------- tiny, safe Markdown renderer (bold, bullets, numbers, tables, headings) ---------- */
function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
    part.startsWith("**") && part.endsWith("**") ? <b key={i}>{part.slice(2, -2)}</b> : <Fragment key={i}>{part.replace(/(^|\s)\*(\S[^*]*\S|\S)\*/g, "$1$2")}</Fragment>,
  );
}

function Markdown({ text }: { text: string }) {
  const lines = text.replace(/\r/g, "").split("\n");
  const out: ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const t = line.trim();
    if (!t) {
      i++;
      continue;
    }
    // table: header row, --- row, body rows
    if (t.startsWith("|") && i + 1 < lines.length && /^\|?\s*:?-{2,}/.test(lines[i + 1].trim())) {
      const cells = (l: string) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
      const head = cells(t);
      const body: string[][] = [];
      i += 2;
      while (i < lines.length && lines[i].trim().startsWith("|")) body.push(cells(lines[i++]));
      out.push(
        <Box key={`t${i}`} sx={{ overflowX: "auto", my: 0.75 }}>
          <Table size="small" sx={{ "& td, & th": { px: 0.75, py: 0.4, fontSize: "0.78rem" } }}>
            <TableHead>
              <TableRow>{head.map((h, j) => <TableCell key={j} sx={{ fontWeight: 800 }}>{inline(h)}</TableCell>)}</TableRow>
            </TableHead>
            <TableBody>
              {body.map((r, k) => <TableRow key={k}>{r.map((c, j) => <TableCell key={j}>{inline(c)}</TableCell>)}</TableRow>)}
            </TableBody>
          </Table>
        </Box>,
      );
      continue;
    }
    // bullet / numbered list
    const bullet = /^([-*•]|\d+[.)])\s+/;
    if (bullet.test(t)) {
      const ordered = /^\d/.test(t);
      const items: string[] = [];
      while (i < lines.length && bullet.test(lines[i].trim())) items.push(lines[i++].trim().replace(bullet, ""));
      out.push(
        <Box key={`l${i}`} component={ordered ? "ol" : "ul"} sx={{ my: 0.5, pl: 2.5 }}>
          {items.map((it, k) => <Typography key={k} component="li" variant="body2" sx={{ mb: 0.25 }}>{inline(it)}</Typography>)}
        </Box>,
      );
      continue;
    }
    const heading = /^#{1,4}\s+/.exec(t);
    out.push(
      <Typography key={`p${i}`} variant="body2" sx={{ my: 0.5, fontWeight: heading ? 800 : 400 }}>
        {inline(heading ? t.slice(heading[0].length) : t)}
      </Typography>,
    );
    i++;
  }
  return <>{out}</>;
}

/** Floating "Ask about the data" chat: answers questions about the Weekly Sales
 * table and the Design Suggestion table (Google Gemini, via the API's /api/chat). */
export default function ChatAssistant() {
  const [open, setOpen] = useState(false);
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [msgs, busy, open]);

  async function send(question: string) {
    const q = question.trim();
    if (!q || busy) return;
    const history = msgs.filter((m) => !m.error).slice(-HISTORY_TURNS).map(({ role, text }) => ({ role, text }));
    setMsgs((m) => [...m, { role: "user", text: q }]);
    setInput("");
    setBusy(true);
    try {
      const res = await apiPostJson<{ answer: string }>("/api/chat", { question: q, history });
      setMsgs((m) => [...m, { role: "model", text: res.answer }]);
    } catch (e) {
      setMsgs((m) => [...m, { role: "model", text: e instanceof Error ? e.message : "Something went wrong.", error: true }]);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {!open && (
        <Tooltip title="Ask about sales and suggestions" placement="left">
          <Fab onClick={() => setOpen(true)} aria-label="Open data chat" sx={{ position: "fixed", right: 24, bottom: 24, zIndex: 1300, bgcolor: ACCENT, color: "#fff", "&:hover": { bgcolor: ACCENT, opacity: 0.9 } }}>
            <ChatIcon />
          </Fab>
        </Tooltip>
      )}
      {open && (
        <Paper
          elevation={8}
          sx={{ position: "fixed", right: { xs: 8, sm: 24 }, bottom: { xs: 8, sm: 24 }, zIndex: 1300, width: { xs: "calc(100vw - 16px)", sm: 420 }, height: { xs: "75vh", sm: 600 }, maxHeight: "calc(100vh - 48px)", display: "flex", flexDirection: "column", borderRadius: 2, overflow: "hidden" }}
        >
          <Stack direction="row" sx={{ alignItems: "center", px: 1.5, py: 1, bgcolor: ACCENT, color: "#fff" }}>
            <ChatIcon fontSize="small" sx={{ mr: 1 }} />
            <Box sx={{ flexGrow: 1 }}>
              <Typography variant="subtitle2" sx={{ fontWeight: 800, lineHeight: 1.2 }}>Ask about the data</Typography>
              <Typography variant="caption" sx={{ opacity: 0.8 }}>Weekly sales and design suggestions</Typography>
            </Box>
            {msgs.length > 0 && (
              <Tooltip title="New chat">
                <IconButton size="small" onClick={() => setMsgs([])} sx={{ color: "#fff" }} aria-label="New chat"><RestartAltIcon fontSize="small" /></IconButton>
              </Tooltip>
            )}
            <IconButton size="small" onClick={() => setOpen(false)} sx={{ color: "#fff" }} aria-label="Close chat"><CloseIcon fontSize="small" /></IconButton>
          </Stack>

          <Box sx={{ flexGrow: 1, overflowY: "auto", p: 1.5, bgcolor: "#f8fafc" }}>
            {msgs.length === 0 && (
              <Box>
                <Typography variant="body2" sx={{ color: MUTED, mb: 1 }}>
                  Ask anything about the Weekly Sales table or the Design Suggestion table. Answers come only from that data.
                </Typography>
                <Stack spacing={0.75} sx={{ alignItems: "flex-start" }}>
                  {STARTERS.map((s) => (
                    <Chip key={s} label={s} onClick={() => send(s)} variant="outlined" sx={{ height: "auto", py: 0.5, "& .MuiChip-label": { whiteSpace: "normal" }, cursor: "pointer" }} />
                  ))}
                </Stack>
              </Box>
            )}
            {msgs.map((m, i) => (
              <Box key={i} sx={{ display: "flex", justifyContent: m.role === "user" ? "flex-end" : "flex-start", mb: 1 }}>
                <Box
                  sx={{
                    maxWidth: "88%", px: 1.25, py: 0.75, borderRadius: 2,
                    bgcolor: m.role === "user" ? ACCENT : m.error ? "rgba(220,38,38,0.08)" : "#fff",
                    color: m.role === "user" ? "#fff" : m.error ? "#b91c1c" : "inherit",
                    border: m.role === "user" ? "none" : "1px solid", borderColor: "divider",
                  }}
                >
                  {m.role === "user" ? <Typography variant="body2" sx={{ whiteSpace: "pre-wrap" }}>{m.text}</Typography> : <Markdown text={m.text} />}
                </Box>
              </Box>
            ))}
            {busy && (
              <Stack direction="row" spacing={1} sx={{ alignItems: "center", color: MUTED }}>
                <CircularProgress size={14} sx={{ color: ACCENT }} />
                <Typography variant="caption">Looking at the data…</Typography>
              </Stack>
            )}
            <div ref={endRef} />
          </Box>

          <Box component="form" onSubmit={(e) => { e.preventDefault(); void send(input); }} sx={{ display: "flex", gap: 1, p: 1, borderTop: "1px solid", borderColor: "divider" }}>
            <TextField
              size="small"
              fullWidth
              multiline
              maxRows={4}
              placeholder="Type a question…"
              value={input}
              onChange={(e) => setInput(e.target.value.slice(0, 1000))}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void send(input);
                }
              }}
              disabled={busy}
            />
            <IconButton type="submit" disabled={busy || !input.trim()} sx={{ color: ACCENT }} aria-label="Send"><SendIcon /></IconButton>
          </Box>
        </Paper>
      )}
    </>
  );
}
