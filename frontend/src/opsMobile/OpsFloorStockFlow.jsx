import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  IconButton,
  InputAdornment,
  LinearProgress,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import { alpha } from "@mui/material/styles";
import CheckCircleOutlineIcon from "@mui/icons-material/CheckCircleOutline";
import CloseIcon from "@mui/icons-material/Close";
import SearchIcon from "@mui/icons-material/Search";
import {
  getInventoryStockCheckDraft,
  saveInventoryStockCheckDraft,
  submitInventoryStockCheck,
} from "../api";
import OpsMobileShell from "./OpsMobileShell";
import OpsStickyActionBar from "./OpsStickyActionBar";
import MobilePinHeader from "./MobilePinHeader";
import { OPS_MOBILE } from "./tokens";
import OpsFloorStockCard from "./OpsFloorStockCard";
import {
  createStockDraftAutosave,
  createStockSubmitController,
} from "./createStockDraftAutosave";
import {
  emptyFloorFilterMessage,
  filterFloorStockItems,
  stockCheckDueItems,
  stockCheckProgress,
} from "../utils/inventoryFloorHelpers";
import { groupItemsByCategory } from "../utils/inventoryHelpers";
import { businessTodayYmd } from "../utils/businessTime";
import { useI18n } from "../i18n/I18nContext";
import { fill, invCopy } from "../components/inventory/inventoryCopy";

const MODES = [
  { key: "count", label: "Count" },
  { key: "low", label: "Low" },
  { key: "out", label: "Out" },
  { key: "recount", label: "Recount" },
];

/**
 * PIN / shared-device floor stock-count flow.
 */
export default function OpsFloorStockFlow({
  user,
  items,
  categories,
  varianceThreshold,
  onRefresh,
  onBack,
  onLock,
  onDone,
}) {
  const { locale, t } = useI18n();
  const copy = invCopy(locale);
  const displayName = user?.display_name || user?.username || copy.unknownUser;
  const [phase, setPhase] = useState("counting"); // counting | completed
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [mode, setMode] = useState("count");
  const [checkType, setCheckType] = useState("FULL");
  const [categoryId, setCategoryId] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [counts, setCounts] = useState({});
  const [notes, setNotes] = useState({});
  const [varianceReasons, setVarianceReasons] = useState({});
  const [statuses, setStatuses] = useState({});
  const [recounts, setRecounts] = useState({});
  const [threshold, setThreshold] = useState(varianceThreshold ?? 5);
  const [saveState, setSaveState] = useState(""); // '' | saving | saved | error
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [submitSummary, setSubmitSummary] = useState(null);
  const [pendingTick, setPendingTick] = useState(0);

  const stateRef = useRef({});
  const autosaveRef = useRef(null);
  const submitRef = useRef(null);
  const searchInputRef = useRef(null);

  stateRef.current = { counts, notes, varianceReasons, statuses, recounts, items, checkType };

  const buildLines = useCallback(() => {
    const { counts: c, notes: n, varianceReasons: vr, statuses: st, recounts: rc, items: all, checkType: kind } =
      stateRef.current;
    const weekly = stockCheckDueItems(all, kind || "FULL");
    return weekly
      .map((i) => {
        const isStatus = String(i.tracking_mode || "QUANTITY").toUpperCase() === "STATUS";
        const needsRecount = Boolean(rc[i.id]);
        if (isStatus) {
          const status = st[i.id];
          if (!status && !needsRecount) return null;
          return {
            item_id: i.id,
            status_level: status || null,
            counted_qty: null,
            note: n[i.id] || null,
            variance_reason: null,
            needs_recount: needsRecount,
          };
        }
        if (needsRecount) {
          return {
            item_id: i.id,
            counted_qty: c[i.id] === "" || c[i.id] == null ? null : parseFloat(c[i.id]),
            note: n[i.id] || "Marked for recount",
            variance_reason: vr[i.id] || null,
            needs_recount: true,
          };
        }
        if (c[i.id] === "" || c[i.id] == null) return null;
        return {
          item_id: i.id,
          counted_qty: parseFloat(c[i.id]),
          note: n[i.id] || null,
          variance_reason: vr[i.id] || null,
          needs_recount: false,
        };
      })
      .filter(Boolean);
  }, []);

  useEffect(() => {
    autosaveRef.current = createStockDraftAutosave({
      debounceMs: 450,
      buildLines,
      getNotesMeta: () => `Draft by ${displayName}`,
      isBlocked: () => phase !== "counting" || submitting,
      saveDraft: async ({ lines, notes: meta }) => {
        setSaveState("saving");
        await saveInventoryStockCheckDraft({ lines, notes: meta, check_type: stateRef.current.checkType || "FULL" });
      },
      onSaved: () => {
        setSaveState("saved");
        setError("");
        setPendingTick((x) => x + 1);
      },
      onError: (msg) => {
        setSaveState("error");
        setError(locale === "es" && msg === "Couldn’t save. Try again." ? copy.saveFailedShort : (msg || copy.saveFailedShort));
      },
    });
    submitRef.current = createStockSubmitController({
      buildLines,
      isBlocked: () => phase !== "counting",
      submitCheck: async ({ lines }) => {
        const res = await submitInventoryStockCheck({
          lines,
          oneshot: true,
          check_type: stateRef.current.checkType || "FULL",
          notes: `Stock check ${businessTodayYmd()}`,
        });
        return res;
      },
      onSuccess: (res) => {
        const submitted = res?.data?.lines_submitted;
        setSubmitSummary({
          lines: submitted ?? buildLines().length,
          low: res?.data?.items_low || 0,
          out: res?.data?.items_out || 0,
          toOrder: res?.data?.items_to_order || 0,
          suggestions: res?.data?.reorder_suggestions || [],
        });
        setCounts({});
        setNotes({});
        setVarianceReasons({});
        setStatuses({});
        setRecounts({});
        setPhase("completed");
        setError("");
        onRefresh?.();
      },
      onError: (msg) => setError(locale === "es" && msg === "Couldn’t submit. Try again." ? copy.submitFailedShort : (msg || copy.submitFailedShort)),
    });
    return () => autosaveRef.current?.dispose();
  }, [buildLines, copy, displayName, locale, phase, submitting, onRefresh]);

  const loadDraft = useCallback(async () => {
    try {
      setLoading(true);
      setLoadError("");
      const res = await getInventoryStockCheckDraft({ check_type: checkType });
      setThreshold(res?.data?.variance_threshold ?? varianceThreshold ?? 5);
      const draft = res?.data?.draft;
      if (draft?.lines) {
        const nextCounts = {};
        const nextNotes = {};
        const nextReasons = {};
        const nextStatuses = {};
        const nextRecounts = {};
        Object.values(draft.lines).forEach((ln) => {
          nextCounts[ln.item_id] = ln.counted_qty ?? "";
          nextNotes[ln.item_id] = ln.note ?? "";
          nextReasons[ln.item_id] = ln.variance_reason ?? "";
          if (ln.status_level) nextStatuses[ln.item_id] = ln.status_level;
          if (ln.needs_recount) nextRecounts[ln.item_id] = true;
        });
        setCounts(nextCounts);
        setNotes(nextNotes);
        setVarianceReasons(nextReasons);
        setStatuses(nextStatuses);
        setRecounts(nextRecounts);
      }
      setRecounts((prev) => {
        const next = { ...prev };
        (items || []).forEach((i) => {
          if (i.needs_recount && next[i.id] == null) next[i.id] = true;
        });
        return next;
      });
      setPhase("counting");
    } catch {
      setLoadError(copy.loadFailedShort);
    } finally {
      setLoading(false);
    }
  }, [varianceThreshold, items, checkType, copy]);

  useEffect(() => {
    loadDraft();
  }, [loadDraft]);

  useEffect(() => {
    if (searchOpen) {
      const t = setTimeout(() => searchInputRef.current?.focus?.(), 50);
      return () => clearTimeout(t);
    }
    return undefined;
  }, [searchOpen]);

  const scheduleSave = () => {
    setSaveState("saving");
    autosaveRef.current?.schedule();
    setPendingTick((x) => x + 1);
  };

  const visibleItems = useMemo(
    () => filterFloorStockItems(items, mode, { search, draftRecounts: recounts, checkType }),
    [items, mode, search, recounts, checkType],
  );

  const grouped = useMemo(
    () => groupItemsByCategory(visibleItems, categories),
    [visibleItems, categories],
  );

  const progress = stockCheckProgress(items, counts, statuses, recounts, checkType);
  void pendingTick;

  const handleSubmit = async () => {
    if (submitting) return;
    setSubmitting(true);
    setError("");
    try {
      await submitRef.current?.submit();
    } finally {
      setSubmitting(false);
    }
  };

  if (phase === "completed") {
    return (
      <OpsMobileShell contentSx={{ gap: 1.5, pb: 10 }}>
        <Box
          sx={{
            width: "100%",
            borderRadius: `${OPS_MOBILE.radius.card}px`,
            bgcolor: alpha("#fff", 0.96),
            p: 2,
            boxShadow: `0 8px 28px -16px ${alpha(OPS_MOBILE.navy, 0.35)}`,
          }}
        >
          <MobilePinHeader title={copy.pinStock} onBack={onBack} backLabel={t("nav.home")} onLock={onLock} identity={displayName} />
          <Stack direction="row" spacing={1} alignItems="center" sx={{ py: 2 }}>
            <CheckCircleOutlineIcon sx={{ color: OPS_MOBILE.success, fontSize: 28 }} />
            <Box>
              <Typography sx={{ fontWeight: 900, color: OPS_MOBILE.navy }}>{copy.submittedTitle}</Typography>
              {submitSummary?.lines != null ? (
                <Typography sx={{ fontWeight: 700, color: OPS_MOBILE.muted, fontSize: "0.9rem" }}>
                  {fill(submitSummary.lines === 1 ? copy.floorSummaryOne : copy.floorSummaryMany, {
                    checked: submitSummary.lines,
                    low: submitSummary.low || 0,
                    out: submitSummary.out || 0,
                    toOrder: submitSummary.toOrder || 0,
                  })}
                </Typography>
              ) : null}
            </Box>
          </Stack>
        </Box>
        <Box sx={{ px: 0.5 }}>
          <Typography sx={{ fontWeight: 900, color: OPS_MOBILE.navy, mb: 1 }}>{copy.itemsToOrder}</Typography>
          {(submitSummary?.suggestions || []).length === 0 ? (
            <Typography sx={{ color: OPS_MOBILE.muted, fontWeight: 700 }}>{copy.nothingToOrder}</Typography>
          ) : (submitSummary.suggestions || []).map((row) => (
            <Typography key={row.id || row.item_id} sx={{ fontWeight: 700, py: 0.4 }}>
              {row.vendor_name || row.vendor || copy.vendor} · {row.name || row.item_name}: {row.suggested_qty ?? copy.setTarget} {row.purchase_unit || row.unit || ""}
            </Typography>
          ))}
          <Button
            sx={{ mt: 1, textTransform: "none", fontWeight: 800 }}
            onClick={async () => {
              const text = (submitSummary?.suggestions || []).map((row) => `${row.vendor_name || copy.vendor} — ${row.name || row.item_name}: ${row.suggested_qty ?? ""}`).join("\n");
              try {
                if (navigator.share) await navigator.share({ title: copy.itemsToOrder, text: text || copy.nothingToOrder });
                else await navigator.clipboard.writeText(text || copy.nothingToOrder);
              } catch { /* share may be cancelled */ }
            }}
          >
            {copy.copyList}
          </Button>
        </Box>
        <OpsStickyActionBar
          sx={{
            position: "fixed",
            left: 0,
            right: 0,
            bottom: 0,
            px: 2,
            maxWidth: 420,
            mx: "auto",
          }}
        >
          <Button
            fullWidth
            variant="contained"
            onClick={onDone}
            sx={{
              minHeight: 56,
              textTransform: "none",
              fontWeight: 900,
              fontSize: "1.05rem",
              borderRadius: `${OPS_MOBILE.radius.button}px`,
              bgcolor: OPS_MOBILE.navy,
            }}
          >
            {copy.done}
          </Button>
        </OpsStickyActionBar>
      </OpsMobileShell>
    );
  }

  return (
    <OpsMobileShell contentSx={{ gap: 1.25, pb: 10 }}>
      <Box
        sx={{
          width: "100%",
          borderRadius: `${OPS_MOBILE.radius.card}px`,
          bgcolor: alpha("#fff", 0.96),
          p: { xs: 1.5, sm: 2 },
          boxShadow: `0 8px 28px -16px ${alpha(OPS_MOBILE.navy, 0.35)}`,
          display: "flex",
          flexDirection: "column",
          gap: 1.25,
        }}
      >
        <MobilePinHeader title={copy.pinStock} onBack={onBack} backLabel={t("nav.home")} onLock={onLock} identity={displayName} />

        <Stack direction="row" alignItems="center" spacing={1}>
          {mode === "count" ? (
            <Typography sx={{ fontWeight: 800, color: OPS_MOBILE.navy, flexShrink: 0 }}>
              {fill(copy.progressCount, { done: progress.done, total: progress.total })}
            </Typography>
          ) : (
            <Typography sx={{ fontWeight: 800, color: OPS_MOBILE.muted, flexShrink: 0 }}>
              {visibleItems.length}
            </Typography>
          )}
          <Box sx={{ flex: 1 }} />
          {saveState === "saving" ? (
            <Typography sx={{ fontWeight: 700, fontSize: "0.8rem", color: OPS_MOBILE.muted }}>{copy.saving}</Typography>
          ) : null}
          {saveState === "saved" ? (
            <Typography sx={{ fontWeight: 700, fontSize: "0.8rem", color: OPS_MOBILE.success }}>{copy.saved}</Typography>
          ) : null}
          <IconButton
            aria-label={copy.searchAria}
            onClick={() => {
              setSearchOpen((v) => {
                if (v) setSearch("");
                return !v;
              });
            }}
            sx={{ width: 48, height: 48 }}
          >
            {searchOpen ? <CloseIcon /> : <SearchIcon />}
          </IconButton>
        </Stack>

        {mode === "count" && progress.total > 0 ? (
          <LinearProgress
            variant="determinate"
            value={progress.total ? (100 * progress.done) / progress.total : 0}
            sx={{
              height: 5,
              borderRadius: 99,
              bgcolor: alpha(OPS_MOBILE.navy, 0.08),
              "& .MuiLinearProgress-bar": { bgcolor: OPS_MOBILE.cobalt, borderRadius: 99 },
            }}
          />
        ) : null}

        <Box
          sx={{
            display: "flex",
            gap: 0.75,
            overflowX: "auto",
            WebkitOverflowScrolling: "touch",
            pb: 0.25,
          }}
        >
          {MODES.map((m) => {
            const active = mode === m.key;
            return (
              <Button
                key={m.key}
                onClick={() => setMode(m.key)}
                sx={{
                  flexShrink: 0,
                  minHeight: 40,
                  px: 1.5,
                  borderRadius: 999,
                  textTransform: "none",
                  fontWeight: active ? 900 : 700,
                  fontSize: m.key === "count" ? "0.95rem" : "0.85rem",
                  bgcolor: active ? alpha(OPS_MOBILE.cobalt, 0.18) : alpha(OPS_MOBILE.navy, 0.04),
                  color: OPS_MOBILE.navy,
                }}
              >
                {m.key === "count" ? copy.count : m.key === "low" ? copy.low : m.key === "out" ? copy.out : copy.recount}
              </Button>
            );
          })}
        </Box>

        {searchOpen ? (
          <TextField
            inputRef={searchInputRef}
            fullWidth
            size="small"
            placeholder={copy.searchPlaceholder}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            InputProps={{
              startAdornment: (
                <InputAdornment position="start">
                  <SearchIcon fontSize="small" />
                </InputAdornment>
              ),
              endAdornment: search ? (
                <InputAdornment position="end">
                  <IconButton size="small" aria-label={copy.clearSearch} onClick={() => setSearch("")}>
                    <CloseIcon fontSize="small" />
                  </IconButton>
                </InputAdornment>
              ) : null,
            }}
          />
        ) : null}

        {error ? (
          <Alert
            severity="error"
            action={
              saveState === "error" ? (
                <Button color="inherit" size="small" onClick={() => autosaveRef.current?.flushNow()}>
                  {copy.retry}
                </Button>
              ) : null
            }
            onClose={() => setError("")}
            sx={{ borderRadius: 2 }}
          >
            {error}
          </Alert>
        ) : null}

        {loadError ? (
          <Stack spacing={1.5} sx={{ py: 3, alignItems: "center" }}>
            <Typography sx={{ fontWeight: 800 }}>{loadError}</Typography>
            <Button onClick={loadDraft} sx={{ fontWeight: 800, textTransform: "none", minHeight: 48 }}>
              {copy.retry}
            </Button>
          </Stack>
        ) : null}

        {loading && !loadError ? (
          <Stack spacing={1.25}>
            {[0, 1, 2].map((i) => (
              <Box
                key={i}
                sx={{
                  height: 96,
                  borderRadius: `${OPS_MOBILE.radius.card}px`,
                  bgcolor: alpha(OPS_MOBILE.navy, 0.06),
                }}
              />
            ))}
          </Stack>
        ) : null}

        {!loading && !loadError && visibleItems.length === 0 ? (
          <Typography sx={{ fontWeight: 800, textAlign: "center", py: 4, color: OPS_MOBILE.navy }}>
            {checkType === "QUICK" && mode === "count" ? copy.noQuickItemsFloor : emptyFloorFilterMessage(mode, locale)}
          </Typography>
        ) : null}

        <Box sx={{ display: "flex", gap: 0.75, overflowX: "auto", pb: 0.25 }}>
          <Button onClick={() => setCheckType("FULL")} sx={{ flexShrink: 0, minHeight: 40, borderRadius: 999, textTransform: "none", fontWeight: 800, bgcolor: checkType === "FULL" ? alpha(OPS_MOBILE.cobalt, 0.18) : alpha(OPS_MOBILE.navy, 0.04), color: OPS_MOBILE.navy }}>{copy.full}</Button>
          <Button onClick={() => setCheckType("QUICK")} sx={{ flexShrink: 0, minHeight: 40, borderRadius: 999, textTransform: "none", fontWeight: 800, bgcolor: checkType === "QUICK" ? alpha(OPS_MOBILE.cobalt, 0.18) : alpha(OPS_MOBILE.navy, 0.04), color: OPS_MOBILE.navy }}>{copy.quick}</Button>
          {grouped.map((cat) => (
            <Button key={cat.id} onClick={() => setCategoryId(String(cat.id))} sx={{ flexShrink: 0, minHeight: 40, borderRadius: 999, textTransform: "none", fontWeight: 800, bgcolor: String(categoryId || grouped[0]?.id) === String(cat.id) ? alpha(OPS_MOBILE.cobalt, 0.18) : "transparent", color: OPS_MOBILE.navy }}>
              {cat.short_label || cat.name}
            </Button>
          ))}
        </Box>
        {grouped.length > 1 ? (
          <Button
            onClick={() => {
              const ids = grouped.map((cat) => String(cat.id));
              const current = String(categoryId || ids[0] || "");
              const index = ids.indexOf(current);
              setCategoryId(ids[(index + 1) % ids.length]);
            }}
            sx={{ textTransform: "none", fontWeight: 800, alignSelf: "flex-start" }}
          >
            {copy.next}
          </Button>
        ) : null}

        {!loading && !loadError
          ? grouped.filter((cat) => String(cat.id) === String(categoryId || grouped[0]?.id || "")).map((cat) => (
              <Box key={cat.id} sx={{ display: "flex", flexDirection: "column", gap: 1.25 }}>
                <Typography
                  sx={{
                    fontWeight: 800,
                    fontSize: "0.75rem",
                    letterSpacing: 0.4,
                    textTransform: "uppercase",
                    color: OPS_MOBILE.muted,
                    px: 0.25,
                  }}
                >
                  {cat.name}
                </Typography>
                {cat.items.map((item) => (
                  <OpsFloorStockCard
                    key={item.id}
                    item={item}
                    countValue={counts[item.id] ?? ""}
                    noteValue={notes[item.id] ?? ""}
                    varianceReason={varianceReasons[item.id] ?? ""}
                    varianceThreshold={threshold}
                    statusValue={statuses[item.id] ?? ""}
                    needsRecount={Boolean(recounts[item.id])}
                    onCountChange={(v) => {
                      setCounts((p) => ({ ...p, [item.id]: v }));
                      scheduleSave();
                    }}
                    onNoteChange={(v) => {
                      setNotes((p) => ({ ...p, [item.id]: v }));
                      scheduleSave();
                    }}
                    onVarianceReasonChange={(v) => {
                      setVarianceReasons((p) => ({ ...p, [item.id]: v }));
                      scheduleSave();
                    }}
                    onStatusChange={(v) => {
                      setStatuses((p) => ({ ...p, [item.id]: v }));
                      scheduleSave();
                    }}
                    onRecountChange={(v) => {
                      setRecounts((p) => ({ ...p, [item.id]: Boolean(v) }));
                      scheduleSave();
                    }}
                  />
                ))}
              </Box>
            ))
          : null}
      </Box>

      {phase === "counting" && mode === "count" && !loading ? (
        <OpsStickyActionBar
          sx={{
            position: "fixed",
            left: 0,
            right: 0,
            bottom: 0,
            px: 2,
            maxWidth: 420,
            mx: "auto",
            borderTop: `1px solid ${alpha(OPS_MOBILE.navy, 0.08)}`,
          }}
        >
          <Button
            fullWidth
            variant="contained"
            disabled={submitting}
            onClick={handleSubmit}
            startIcon={submitting ? <CircularProgress size={18} color="inherit" /> : null}
            sx={{
              minHeight: 56,
              textTransform: "none",
              fontWeight: 900,
              fontSize: "1.05rem",
              borderRadius: `${OPS_MOBILE.radius.button}px`,
              bgcolor: OPS_MOBILE.cobalt,
            }}
          >
            {submitting ? copy.submitting : copy.submitCheck}
          </Button>
        </OpsStickyActionBar>
      ) : null}
    </OpsMobileShell>
  );
}
