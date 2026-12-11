import { useEffect, useMemo, useState } from "react";
import { Alert, Box, Button, Chip, Stack, Tab, Tabs, TextField, Typography } from "@mui/material";
import { getInventoryStockCheckDraft, saveInventoryStockCheckDraft, submitInventoryStockCheck } from "../../api";
import { QtyStepper, SectionCard } from "./InventoryShared";
import { stockCheckDueItems } from "../../utils/inventoryFloorHelpers";
import { useI18n } from "../../i18n/I18nContext";
import { fill, invCopy, shownError, translateApiError } from "./inventoryCopy";

const STATUS = ["OK", "LOW", "OUT"];

function lineDone(item, counts, statuses) {
  if (String(item.tracking_mode || "QUANTITY").toUpperCase() === "STATUS") return Boolean(statuses[item.id]);
  return counts[item.id] !== "" && counts[item.id] != null;
}

export default function StockCheckTab({ items, categories, latestCheck, onRefresh, onMessage, initialType = "FULL", canConfigure = false }) {
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const [checkType, setCheckType] = useState(initialType === "QUICK" ? "QUICK" : "FULL");
  const [counts, setCounts] = useState({});
  const [statuses, setStatuses] = useState({});
  const [categoryId, setCategoryId] = useState("all");
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [summary, setSummary] = useState(null);
  const [conflicts, setConflicts] = useState([]);
  const due = useMemo(() => stockCheckDueItems(items, checkType), [items, checkType]);
  const cats = useMemo(() => {
    const ids = new Set(due.map((i) => String(i.category_id || "")));
    return (categories || []).filter((c) => ids.has(String(c.id)));
  }, [categories, due]);
  const visible = due.filter((item) => {
    if (categoryId !== "all" && String(item.category_id) !== String(categoryId)) return false;
    const q = query.trim().toLowerCase();
    return !q || String(item.name || item.item_name || "").toLowerCase().includes(q);
  });
  const done = due.filter((item) => lineDone(item, counts, statuses)).length;

  useEffect(() => {
    setCheckType(initialType === "QUICK" ? "QUICK" : "FULL");
  }, [initialType]);

  useEffect(() => {
    let cancel = false;
    (async () => {
      try {
        const res = await getInventoryStockCheckDraft({ check_type: checkType });
        if (cancel) return;
        const nextCounts = {};
        const nextStatus = {};
        const draftLines = res?.data?.draft?.lines;
        const lineList = Array.isArray(draftLines) ? draftLines : Object.values(draftLines || {});
        lineList.forEach((line) => {
          if (line.counted_qty != null) nextCounts[line.item_id] = String(line.counted_qty);
          if (line.status_level) nextStatus[line.item_id] = line.status_level;
        });
        setCounts(nextCounts);
        setStatuses(nextStatus);
      } catch {
        /* a missing draft is a new check */
      }
    })();
    return () => {
      cancel = true;
    };
  }, [checkType]);

  const lines = () => due.map((item) => ({
    item_id: item.id,
    counted_qty: String(item.tracking_mode || "").toUpperCase() === "STATUS" ? null : (counts[item.id] === "" || counts[item.id] == null ? null : Number(counts[item.id])),
    status_level: statuses[item.id] || null,
    previous_on_hand: item.current_on_hand,
    previous_status_level: item.status_level || null,
  }));

  const save = async () => {
    setBusy(true);
    try {
      await saveInventoryStockCheckDraft({ check_type: checkType, lines: lines() });
      onMessage?.({ type: "success", text: copy.draftSaved });
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.draftFailed) });
    } finally {
      setBusy(false);
    }
  };

  const submit = async (acknowledge = false) => {
    setBusy(true);
    try {
      const res = await submitInventoryStockCheck({
        check_type: checkType,
        lines: lines(),
        acknowledge_conflicts: acknowledge,
      });
      setSummary(res?.data || null);
      setConflicts([]);
      onRefresh?.();
    } catch (e) {
      const data = e?.response?.data || {};
      if (e?.response?.status === 409 && data.conflicts) setConflicts(data.conflicts);
      onMessage?.({ type: "error", text: translateApiError(locale, data.error) || copy.submitFailed });
    } finally {
      setBusy(false);
    }
  };

  const categoryIndex = cats.findIndex((c) => String(c.id) === String(categoryId));
  const nextCategory = () => {
    const next = cats[categoryIndex + 1];
    if (next) setCategoryId(String(next.id));
  };

  if (summary) {
    const rows = summary.reorder_suggestions || [];
    return (
      <SectionCard title={copy.itemsToOrder} subtitle={fill(copy.checkedSummary, { checked: summary.items_checked || done, low: summary.items_low || 0, out: summary.items_out || 0 })}>
        <Button sx={{ mb: 1 }} onClick={async () => {
          const text = rows.map((row) => `${row.vendor_name || copy.noVendor} — ${row.name || row.item_name}: ${row.suggested_qty ?? copy.setTarget} ${row.purchase_unit || row.unit || ""}`).join("\n");
          try { await navigator.clipboard.writeText(text); onMessage?.({ type: "success", text: copy.copied }); } catch { /* clipboard may be blocked */ }
        }}>{copy.copy}</Button>
        {rows.length === 0 ? <Typography variant="body2">{copy.nothingToOrder}</Typography> : rows.map((row) => (
          <Typography key={row.id} variant="body2" sx={{ py: 0.4 }}>{row.vendor_name || copy.noVendor} · {row.name || row.item_name}: {row.suggested_qty ?? copy.setTarget} {row.purchase_unit || row.unit || ""}</Typography>
        ))}
        <Button sx={{ mt: 2 }} onClick={() => setSummary(null)}>{copy.backToCheck}</Button>
      </SectionCard>
    );
  }

  return (
    <Stack spacing={1.5} sx={{ pb: 10 }}>
      <Stack direction="row" spacing={1}>
        <Button variant={checkType === "FULL" ? "contained" : "outlined"} onClick={() => setCheckType("FULL")}>{copy.full}</Button>
        <Button variant={checkType === "QUICK" ? "contained" : "outlined"} onClick={() => setCheckType("QUICK")}>{copy.quick}</Button>
      </Stack>
      <Typography variant="body2" color="text.secondary">{fill(copy.countedProgress, { done, total: due.length })}{latestCheck?.submitted_at ? ` · ${copy.lastCheckBy} ${latestCheck.submitted_by || ""}` : ""}</Typography>
      <Tabs value={categoryId} onChange={(_, value) => setCategoryId(value)} variant="scrollable" scrollButtons="auto">
        <Tab value="all" label={copy.allCategories} />
        {cats.map((cat) => {
          const mine = due.filter((item) => String(item.category_id) === String(cat.id));
          const ready = mine.filter((item) => lineDone(item, counts, statuses)).length;
          return <Tab key={cat.id} value={String(cat.id)} label={`${cat.short_label || cat.name} ${ready}/${mine.length}`} />;
        })}
      </Tabs>
      <TextField size="small" label={copy.search} value={query} onChange={(e) => setQuery(e.target.value)} sx={{ maxWidth: 360 }} />
      {conflicts.length ? <Alert severity="warning">{copy.conflictWarning}</Alert> : null}
      {visible.map((item) => {
        const statusMode = String(item.tracking_mode || "").toUpperCase() === "STATUS";
        return (
          <Box key={item.id} sx={{ py: 1.25, borderBottom: "1px solid", borderColor: "divider" }}>
            <Stack direction={{ xs: "column", sm: "row" }} justifyContent="space-between" spacing={1}>
              <Box>
                <Typography fontWeight={650}>{item.name || item.item_name}</Typography>
                <Typography variant="body2" color="text.secondary">
                  {item.stock_status === "NOT_COUNTED" ? copy.notCounted : `${copy.onHand} ${item.current_on_hand ?? 0}`} {item.stock_unit || item.unit || ""}
                </Typography>
              </Box>
              {statusMode ? (
                <Stack direction="row" spacing={1}>
                  {STATUS.map((level) => (
                    <Button key={level} variant={statuses[item.id] === level ? "contained" : "outlined"} onClick={() => setStatuses((prev) => ({ ...prev, [item.id]: level }))}>{level}</Button>
                  ))}
                  <Chip size="small" label={statuses[item.id] === "OUT" ? copy.out : statuses[item.id] === "LOW" ? copy.low : statuses[item.id] === "OK" ? copy.ok : copy.notCounted} />
                </Stack>
              ) : (
                <Box sx={{ width: { xs: "100%", sm: 240 }, flexShrink: 0 }}>
                  <QtyStepper label={copy.countOnHand} value={counts[item.id] ?? ""} onChange={(value) => setCounts((prev) => ({ ...prev, [item.id]: value }))} min={0} />
                </Box>
              )}
            </Stack>
          </Box>
        );
      })}
      {due.length === 0 ? <Typography variant="body2" color="text.secondary">{checkType === "QUICK" ? (canConfigure ? copy.noQuickItemsAdmin : copy.noQuickItemsFloor) : copy.noFullItems}</Typography> : null}
      <Stack direction="row" spacing={1} sx={{ position: "sticky", bottom: 0, py: 1.5, px: 0.5, bgcolor: "background.paper", borderTop: "1px solid", borderColor: "divider", zIndex: 2 }}>
        {categoryIndex >= 0 && categoryIndex < cats.length - 1 ? <Button onClick={nextCategory}>{copy.nextCategory}</Button> : null}
        <Button onClick={save} disabled={busy}>{copy.saveDraft}</Button>
        <Button variant="contained" onClick={() => submit(conflicts.length > 0)} disabled={busy || due.length === 0}>{copy.submit}</Button>
      </Stack>
    </Stack>
  );
}
