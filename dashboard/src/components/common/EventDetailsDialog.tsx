import { Dialog, DialogContent, DialogTitle, IconButton } from "@mui/material";
import CloseIcon from "@mui/icons-material/Close";
import UpcomingSales from "@/components/common/UpcomingSales";
import type { UpcomingSaleItem } from "@/types";

/** Opens from the Upcoming Sale card: only the Date | Platform | Sale Event table
 * of every platform sale in the next 12 months (2026-12-29, user-requested).
 * kind="festival": opens from the Upcoming Festival card with the festival list. */
export default function EventDetailsDialog({
  open, onClose, sales, weddingDays = [], kind = "sale",
}: {
  open: boolean; onClose: () => void; sales: UpcomingSaleItem[];
  weddingDays?: { month: string; days: number; festivals?: number; festivalNames?: string[] }[]; kind?: "sale" | "festival";
}) {
  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth>
      <DialogTitle sx={{ pr: 6, py: 1, minHeight: 40 }}>
        <IconButton aria-label="Close" onClick={onClose} sx={{ position: "absolute", right: 8, top: 4 }}>
          <CloseIcon fontSize="small" />
        </IconButton>
      </DialogTitle>
      <DialogContent sx={{ pt: 0 }}>
        <UpcomingSales sales={sales} weddingDays={weddingDays} kind={kind} />
      </DialogContent>
    </Dialog>
  );
}
