import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Box,
  Button,
  Checkbox,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  Grid,
  MenuItem,
  Stack,
  Tab,
  Tabs,
  TextField,
  Typography,
} from "@mui/material";
import {
  duplicateInventoryOrder,
  createInventoryOrder,
  getInventoryOrders,
  getInventoryOrdersSummary,
  getInventoryWeeklyOrderReport,
  getInventoryReport,
  receiveInventoryOrder,
} from "../../api";
import { AdjustmentsPanel } from "./SettingsTab";
import RestockDialog from "./RestockDialog";
import ShoppingListPanel from "./ShoppingListPanel";
import { useI18n } from "../../i18n/I18nContext";
import { fill, invCopy, shownError } from "./inventoryCopy";
import {
  CategoryAccordion,
  CurrencyField,
  EstimatedLineTotal,
  LoadingBlock,
  OrderStatusBadge,
  QtyStepper,
  SectionCard,
  StatusAlert,
  SummaryStatCard,
} from "./InventoryShared";
import {
  emptyOrderForm,
  formatCurrency,
  formatDate,
  formatDateTime,
  groupItemsByCategory,
  INV_INPUT_SX,
  parseMoneyInput,
} from "../../utils/inventoryHelpers";
import { businessTodayYmd } from "../../utils/businessTime";

function ReorderItemRow({ item, selected, qty, onSelect, onQtyChange }) {
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const unitCost = item.default_unit_cost || 0;
  const suggested = item.suggested_qty ?? item.suggested_order_qty ?? 1;
  return (
    <PaperRow item={item}>
      <Stack direction="row" alignItems="flex-start" spacing={1}>
        <Checkbox checked={selected} onChange={(e) => onSelect(e.target.checked)} sx={{ mt: 0.5 }} />
        <Box sx={{ flex: 1 }}>
          <Typography fontWeight={700}>{item.name || item.item_name}</Typography>
          <Typography variant="body2" color="text.secondary">
            {item.category_name || item.category} · {fill(copy.onHandReorder, { qty: Number(item.current_on_hand ?? 0), reorder: Number(item.reorder_level ?? 0) })}
          </Typography>
          <Typography variant="caption" color="text.secondary">
            {fill(copy.suggestedLine, { qty: suggested, unit: item.unit || copy.unit, cost: formatCurrency(unitCost) })}
          </Typography>
          <Stack direction={{ xs: "column", sm: "row" }} spacing={1} sx={{ mt: 1.5 }}>
            <TextField
              label={copy.orderQty}
              type="number"
              size="small"
              value={qty}
              onChange={(e) => onQtyChange(e.target.value)}
              inputProps={{ min: 0, step: 1 }}
              sx={{ ...INV_INPUT_SX, maxWidth: 140 }}
            />
            <EstimatedLineTotal qty={qty || suggested} unitCost={unitCost} />
          </Stack>
        </Box>
      </Stack>
    </PaperRow>
  );
}

function PaperRow({ item, children }) {
  return (
    <Box
      sx={{
        p: 2,
        mb: 1.5,
        borderRadius: 2,
        border: "1px solid",
        borderColor: "divider",
      }}
    >
      {children}
    </Box>
  );
}

function CreateOrderDialog({ open, onClose, vendors, suggestions, onSaved }) {
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const today = businessTodayYmd();
  const [form, setForm] = useState(() => ({
    ...emptyOrderForm(),
    order_date: today,
      lines: (suggestions || []).map((s) => ({
      item_id: s.id,
      item_name: s.name || s.item_name,
      qty_ordered: s.suggested_qty ?? s.suggested_order_qty ?? 1,
      unit_cost: s.default_unit_cost == null || s.default_unit_cost === "" ? "" : s.default_unit_cost,
      zero_cost_confirmed: false,
      zero_cost_reason: "",
    })),
  }));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (open) {
      setForm({
        ...emptyOrderForm(),
        order_date: today,
      lines: (suggestions || []).map((s) => ({
      item_id: s.id,
      item_name: s.name || s.item_name,
      qty_ordered: s.suggested_qty ?? s.suggested_order_qty ?? 1,
      unit_cost: s.default_unit_cost == null || s.default_unit_cost === "" ? "" : s.default_unit_cost,
      zero_cost_confirmed: false,
      zero_cost_reason: "",
    })),
      });
      setError("");
    }
  }, [open, suggestions, today]);

  const subtotal = useMemo(
    () => form.lines.reduce((sum, ln) => {
      if (ln.unit_cost === "" || ln.unit_cost == null) return sum;
      const cost = Number(ln.unit_cost);
      if (!Number.isFinite(cost)) return sum;
      return sum + Number(ln.qty_ordered || 0) * cost;
    }, 0),
    [form.lines]
  );

  const grandTotal =
    subtotal +
    parseMoneyInput(form.tax) +
    parseMoneyInput(form.shipping_charge) +
    parseMoneyInput(form.additional_charge) -
    parseMoneyInput(form.discount);

  const onSubmit = async () => {
    if (!form.lines.length) {
      setError(copy.addAtLeast);
      return;
    }
    const finalized = form.status !== "DRAFT";
    if (finalized && !form.vendor_id) {
      setError(copy.errVendorRequired);
      return;
    }
    for (const ln of form.lines) {
      const missing = ln.unit_cost === "" || ln.unit_cost == null;
      const cost = Number(ln.unit_cost);
      if (missing || !Number.isFinite(cost) || cost < 0) {
        if (finalized) {
          setError(copy.errCostRequired);
          return;
        }
        continue;
      }
      if (finalized && cost === 0) {
        if (!ln.zero_cost_confirmed) {
          setError(copy.errZeroConfirm);
          return;
        }
        if (String(ln.zero_cost_reason || "").trim().length < 3) {
          setError(copy.errZeroReason);
          return;
        }
      }
    }
    try {
      setSaving(true);
      await createInventoryOrder({
        vendor_id: form.vendor_id || null,
        vendor_name: form.vendor_name || null,
        order_date: form.order_date,
        expected_date: form.expected_date || null,
        status: form.status,
        tax: parseMoneyInput(form.tax),
        shipping_charge: parseMoneyInput(form.shipping_charge),
        additional_charge: parseMoneyInput(form.additional_charge),
        discount: parseMoneyInput(form.discount),
        notes: form.notes,
        lines: form.lines.map((ln) => ({
          item_id: ln.item_id,
          qty_ordered: Number(ln.qty_ordered),
          unit_cost: ln.unit_cost === "" || ln.unit_cost == null ? null : Number(ln.unit_cost),
          zero_cost_confirmed: Boolean(ln.zero_cost_confirmed),
          zero_cost_reason: ln.zero_cost_reason || "",
        })),
      });
      onSaved?.();
      onClose();
    } catch (e) {
      setError(shownError(locale, e, copy.orderFailed));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="md">
      <DialogTitle>{copy.createOrder}</DialogTitle>
      <DialogContent>
        {error ? <StatusAlert message={{ type: "error", text: error }} /> : null}
        <Grid container spacing={2} sx={{ mt: 0.5 }}>
          <Grid size={{ xs: 12, sm: 6 }}>
            <TextField
              select
              label={copy.vendor}
              fullWidth
              value={form.vendor_id}
              onChange={(e) => {
                const v = vendors.find((x) => String(x.id) === e.target.value);
                setForm((p) => ({ ...p, vendor_id: e.target.value, vendor_name: v?.name || "" }));
              }}
              sx={INV_INPUT_SX}
            >
              <MenuItem value="">{copy.selectVendor}</MenuItem>
              {vendors.map((v) => (
                <MenuItem key={v.id} value={String(v.id)}>{v.name}</MenuItem>
              ))}
            </TextField>
          </Grid>
          <Grid size={{ xs: 6, sm: 3 }}>
            <TextField
              label={copy.orderDate}
              type="date"
              fullWidth
              InputLabelProps={{ shrink: true }}
              value={form.order_date}
              onChange={(e) => setForm((p) => ({ ...p, order_date: e.target.value }))}
              sx={INV_INPUT_SX}
            />
          </Grid>
          <Grid size={{ xs: 6, sm: 3 }}>
            <TextField
              label={copy.expectedDelivery}
              type="date"
              fullWidth
              InputLabelProps={{ shrink: true }}
              value={form.expected_date}
              onChange={(e) => setForm((p) => ({ ...p, expected_date: e.target.value }))}
              sx={INV_INPUT_SX}
            />
          </Grid>
          <Grid size={{ xs: 12, sm: 4 }}>
            <TextField
              select
              label={copy.status}
              fullWidth
              value={form.status}
              onChange={(e) => setForm((p) => ({ ...p, status: e.target.value }))}
              sx={INV_INPUT_SX}
            >
              <MenuItem value="DRAFT">{copy.draft}</MenuItem>
              <MenuItem value="ORDERED">{copy.ordered}</MenuItem>
            </TextField>
          </Grid>
        </Grid>

        <Typography variant="subtitle2" fontWeight={700} sx={{ mt: 2, mb: 1 }}>
          Items
        </Typography>
        {form.lines.map((ln, idx) => (
          <Stack key={ln.item_id} direction={{ xs: "column", sm: "row" }} spacing={1} sx={{ mb: 1 }}>
            <TextField label={copy.item} value={ln.item_name} disabled fullWidth size="small" />
            <TextField
              label={copy.qty}
              type="number"
              size="small"
              value={ln.qty_ordered}
              onChange={(e) => {
                const next = [...form.lines];
                next[idx] = { ...ln, qty_ordered: e.target.value };
                setForm((p) => ({ ...p, lines: next }));
              }}
              sx={{ maxWidth: 100 }}
            />
            <TextField
              label={copy.unitCost}
              type="number"
              size="small"
              value={ln.unit_cost}
              onChange={(e) => {
                const next = [...form.lines];
                next[idx] = { ...ln, unit_cost: e.target.value };
                setForm((p) => ({ ...p, lines: next }));
              }}
              sx={{ maxWidth: 120 }}
            />
            {form.status !== "DRAFT" && Number(ln.unit_cost) === 0 && ln.unit_cost !== "" ? (
              <Stack sx={{ minWidth: 220 }}>
                <FormControlLabel
                  control={<Checkbox checked={Boolean(ln.zero_cost_confirmed)} onChange={(e) => {
                    const next = [...form.lines];
                    next[idx] = { ...ln, zero_cost_confirmed: e.target.checked };
                    setForm((p) => ({ ...p, lines: next }));
                  }} />}
                  label={copy.zeroCostConfirm}
                />
                <TextField
                  label={copy.zeroCostReason}
                  size="small"
                  value={ln.zero_cost_reason || ""}
                  onChange={(e) => {
                    const next = [...form.lines];
                    next[idx] = { ...ln, zero_cost_reason: e.target.value };
                    setForm((p) => ({ ...p, lines: next }));
                  }}
                />
              </Stack>
            ) : null}
          </Stack>
        ))}

        <Grid container spacing={2} sx={{ mt: 1 }}>
          <Grid size={{ xs: 6, sm: 3 }}><CurrencyField label={copy.salesTax} value={form.tax} onChange={(e) => setForm((p) => ({ ...p, tax: e.target.value }))} /></Grid>
          <Grid size={{ xs: 6, sm: 3 }}><CurrencyField label={copy.shipping} value={form.shipping_charge} onChange={(e) => setForm((p) => ({ ...p, shipping_charge: e.target.value }))} /></Grid>
          <Grid size={{ xs: 6, sm: 3 }}><CurrencyField label={copy.otherCharge} value={form.additional_charge} onChange={(e) => setForm((p) => ({ ...p, additional_charge: e.target.value }))} /></Grid>
          <Grid size={{ xs: 6, sm: 3 }}><CurrencyField label={copy.discount} value={form.discount} onChange={(e) => setForm((p) => ({ ...p, discount: e.target.value }))} /></Grid>
        </Grid>
        <Typography variant="body2" sx={{ mt: 2 }}>
          Subtotal {formatCurrency(subtotal)} · Grand total <strong>{formatCurrency(grandTotal)}</strong>
        </Typography>
        <TextField
          label={copy.notes}
          fullWidth
          multiline
          minRows={2}
          value={form.notes}
          onChange={(e) => setForm((p) => ({ ...p, notes: e.target.value }))}
          sx={{ mt: 2, ...INV_INPUT_SX }}
        />
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>{copy.cancel}</Button>
        <Button variant="contained" onClick={onSubmit} disabled={saving}>
          {copy.createOrder}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

function ReceiveOrderDialog({ order, open, onClose, onSaved, onMessage }) {
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const [lines, setLines] = useState([]);
  const [receivedDate, setReceivedDate] = useState(businessTodayYmd());
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (order?.lines) {
      setLines(
        order.lines.map((ln) => ({
          line_id: ln.id,
          item_name: ln.item_name,
          qty_ordered: ln.qty_ordered,
          qty_received: ln.qty_ordered,
          current_on_hand: Number(ln.current_on_hand ?? 0),
          notes: "",
        }))
      );
    }
  }, [order]);

  const onSubmit = async () => {
    try {
      setSaving(true);
      await receiveInventoryOrder(order.id, {
        received_date: receivedDate,
        lines: lines.map((ln) => ({
          line_id: ln.line_id,
          qty_received: Number(ln.qty_received),
          notes: ln.notes || null,
        })),
      });
      onMessage?.({ type: "success", text: copy.orderReceived });
      onSaved?.();
      onClose();
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.receiveFailedMsg) });
    } finally {
      setSaving(false);
    }
  };

  if (!order) return null;

  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>{fill(copy.receiveTitle, { id: order.id })}</DialogTitle>
      <DialogContent>
        <TextField
          label={copy.invoiceDate}
          type="date"
          fullWidth
          InputLabelProps={{ shrink: true }}
          value={receivedDate}
          onChange={(e) => setReceivedDate(e.target.value)}
          sx={{ mb: 2, ...INV_INPUT_SX }}
        />
        {lines.map((ln, idx) => {
          const received = Number(ln.qty_received || 0);
          const current = Number(ln.current_on_hand || 0);
          const next = current + received;
          return (
            <Stack key={ln.line_id} spacing={1.25} sx={{ mb: 2, p: 1.75, border: "1px solid", borderColor: "divider", borderRadius: 2 }}>
              <Typography fontWeight={700}>{ln.item_name}</Typography>
              <Typography variant="body2" color="text.secondary">{fill(copy.orderedQty, { qty: ln.qty_ordered })}</Typography>
              <Grid container spacing={1}>
                <Grid size={{ xs: 4 }}>
                  <Typography variant="caption" color="text.secondary">{copy.currentWord}</Typography>
                  <Typography fontWeight={700}>{current}</Typography>
                </Grid>
                <Grid size={{ xs: 4 }}>
                  <Typography variant="caption" color="text.secondary">{copy.receivedWord}</Typography>
                  <Typography fontWeight={700} color="success.main">+{received}</Typography>
                </Grid>
                <Grid size={{ xs: 4 }}>
                  <Typography variant="caption" color="text.secondary">{copy.newOnHand}</Typography>
                  <Typography fontWeight={800}>{next}</Typography>
                </Grid>
              </Grid>
              <QtyStepper
                label={copy.qtyReceived}
                value={String(ln.qty_received ?? "")}
                onChange={(v) => {
                  const nextLines = [...lines];
                  nextLines[idx] = { ...ln, qty_received: v };
                  setLines(nextLines);
                }}
              />
              <Button
                size="small"
                variant="outlined"
                onClick={() => {
                  const nextLines = [...lines];
                  nextLines[idx] = { ...ln, qty_received: String(ln.qty_ordered) };
                  setLines(nextLines);
                }}
              >
                Receive full order qty ({ln.qty_ordered})
              </Button>
              <TextField
                label={copy.noteOptional}
                value={ln.notes}
                onChange={(e) => {
                  const nextLines = [...lines];
                  nextLines[idx] = { ...ln, notes: e.target.value };
                  setLines(nextLines);
                }}
                sx={INV_INPUT_SX}
              />
            </Stack>
          );
        })}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>{copy.cancel}</Button>
        <Button variant="contained" onClick={onSubmit} disabled={saving}>
          {copy.markReceived}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

function HistoryReportsPanel() {
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const [report, setReport] = useState(null);
  const [weekly, setWeekly] = useState(null);
  const [activity, setActivity] = useState(null);
  const [loading, setLoading] = useState(true);
  const [filters, setFilters] = useState({ start_date: "", end_date: "", item_id: "" });

  const load = useCallback(async () => {
    try {
      setLoading(true);
      const [weeklyRes, activityRes] = await Promise.all([
        getInventoryWeeklyOrderReport(),
        getInventoryReport(filters),
      ]);
      setWeekly(weeklyRes?.data);
      setActivity(activityRes?.data);
      setReport(activityRes?.data);
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  }, [filters]);

  useEffect(() => {
    load();
  }, [load]);

  if (loading) return <LoadingBlock message={copy.loadingReports} />;

  return (
    <Stack spacing={2}>
      {weekly ? (
        <SectionCard
          title={fill(copy.lastWeekRange, { start: formatDate(weekly.start_date), end: formatDate(weekly.end_date) })}
          subtitle={fill(copy.totalOrdered, { total: formatCurrency(weekly.total_ordered), count: weekly.order_count })}
        >
          <Typography variant="subtitle2" fontWeight={700} sx={{ mb: 1 }}>{copy.vendors}</Typography>
          {(weekly.vendors || []).map((v) => (
            <Stack key={v.vendor_name} direction="row" justifyContent="space-between" sx={{ py: 0.5 }}>
              <Typography variant="body2">{v.vendor_name}</Typography>
              <Typography variant="body2" fontWeight={600}>{formatCurrency(v.total)}</Typography>
            </Stack>
          ))}
          <Typography variant="subtitle2" fontWeight={700} sx={{ mt: 2, mb: 1 }}>{copy.items}</Typography>
          {(weekly.items || []).map((it) => (
            <Stack key={it.item_name} direction="row" justifyContent="space-between" sx={{ py: 0.5 }}>
              <Typography variant="body2">{it.item_name}: {it.qty}</Typography>
              <Typography variant="body2" fontWeight={600}>{formatCurrency(it.total)}</Typography>
            </Stack>
          ))}
        </SectionCard>
      ) : null}

      <SectionCard title={copy.activityLog}>
        <Stack direction="row" spacing={1} sx={{ mb: 2, flexWrap: "wrap" }}>
          <TextField
            label={copy.fromDate}
            type="date"
            size="small"
            InputLabelProps={{ shrink: true }}
            value={filters.start_date}
            onChange={(e) => setFilters((p) => ({ ...p, start_date: e.target.value }))}
          />
          <TextField
            label={copy.toDate}
            type="date"
            size="small"
            InputLabelProps={{ shrink: true }}
            value={filters.end_date}
            onChange={(e) => setFilters((p) => ({ ...p, end_date: e.target.value }))}
          />
          <Button variant="outlined" onClick={load}>{copy.apply}</Button>
        </Stack>
        {(activity?.activity || []).slice(0, 50).map((a) => (
          <Stack
            key={`${a.activity_type}-${a.id}`}
            direction="row"
            justifyContent="space-between"
            sx={{ py: 1, borderBottom: "1px solid", borderColor: "divider" }}
          >
            <Typography variant="body2">
              {formatDateTime(a.activity_at)} · {a.activity_type} · {a.item_name}
            </Typography>
            <Typography variant="body2">{fill(copy.activityQty, { qty: a.qty })} · {a.actor || "—"}</Typography>
          </Stack>
        ))}
        {(!activity?.activity || activity.activity.length === 0) ? (
          <Typography variant="body2" color="text.secondary">{copy.noActivity}</Typography>
        ) : null}
        {report?.bag_totals ? (
          <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>
            {fill(copy.bagsSoldLine, { bags: report.bag_totals.total_bags_sold, sales: formatCurrency(report.bag_totals.bags_sales_amount) })}
          </Typography>
        ) : null}
      </SectionCard>
    </Stack>
  );
}

export default function PurchaseOrdersTab({ suggestions, vendors, categories, items, onRefresh, onMessage }) {
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const [subTab, setSubTab] = useState(0);
  const [summary, setSummary] = useState(null);
  const [orders, setOrders] = useState([]);
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState({});
  const [qty, setQty] = useState({});
  const [createOpen, setCreateOpen] = useState(false);
  const [restockOpen, setRestockOpen] = useState(false);
  const [receiveOrder, setReceiveOrder] = useState(null);

  const grouped = useMemo(
    () => groupItemsByCategory(suggestions || [], categories),
    [suggestions, categories]
  );

  const load = useCallback(async () => {
    try {
      setLoading(true);
      const [summaryRes, ordersRes] = await Promise.all([
        getInventoryOrdersSummary(),
        getInventoryOrders(),
      ]);
      setSummary(summaryRes?.data);
      setOrders(ordersRes?.data || []);
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const selectedSuggestions = useMemo(() => {
    return (suggestions || [])
      .filter((s) => selected[s.id])
      .map((s) => ({
        ...s,
        qty_ordered: qty[s.id] || s.suggested_qty || s.suggested_order_qty || 1,
      }));
  }, [suggestions, selected, qty]);

  const onCreateFromSelected = () => {
    if (selectedSuggestions.length === 0) {
      onMessage?.({ type: "error", text: copy.selectItems });
      return;
    }
    setCreateOpen(true);
  };

  if (loading && !summary) return <LoadingBlock />;

  return (
    <Box>
      <Grid container spacing={1.5} sx={{ mb: 2 }}>
        <Grid size={{ xs: 6, sm: 4, md: 2.4 }}>
          <SummaryStatCard label={copy.needReorder} value={summary?.items_needing_reorder ?? 0} color="warning.main" />
        </Grid>
        <Grid size={{ xs: 6, sm: 4, md: 2.4 }}>
          <SummaryStatCard label={copy.lastWeek} value={formatCurrency(summary?.last_week_ordered_total)} />
        </Grid>
        <Grid size={{ xs: 6, sm: 4, md: 2.4 }}>
          <SummaryStatCard label={copy.thisWeek} value={formatCurrency(summary?.this_week_ordered_total)} />
        </Grid>
        <Grid size={{ xs: 6, sm: 4, md: 2.4 }}>
          <SummaryStatCard label={copy.pending} value={summary?.pending_orders ?? 0} />
        </Grid>
        <Grid size={{ xs: 6, sm: 4, md: 2.4 }}>
          <SummaryStatCard label={copy.receivedWeek} value={summary?.received_this_week ?? 0} color="success.main" />
        </Grid>
      </Grid>

      <Tabs value={subTab} onChange={(_, v) => setSubTab(v)} variant="scrollable" sx={{ mb: 2 }}>
        <Tab label={copy.toOrderTab} />
        <Tab label={copy.pendingOrders} />
        <Tab label={copy.purchaseHistory} />
      </Tabs>

      {subTab === 0 ? (
        <Stack spacing={2}>
        <ShoppingListPanel vendors={vendors} locale={locale} refreshKey={orders.length} onMessage={onMessage} />
        <SectionCard
          title={copy.suggestedReorder}
          subtitle={copy.atReorder}
          action={
            <Stack direction="row" spacing={1}>
              <Button variant="contained" size="small" onClick={() => setRestockOpen(true)}>
                {copy.restockTitle}
              </Button>
              <Button variant="outlined" size="small" onClick={() => setCreateOpen(true)}>
                {copy.newOrder}
              </Button>
              <Button variant="contained" size="small" onClick={onCreateFromSelected}>
                {copy.orderSelected}
              </Button>
            </Stack>
          }
        >
          {grouped.length === 0 ? (
            <Typography variant="body2" color="text.secondary">{copy.allAbove}</Typography>
          ) : (
            grouped.map((cat, idx) => (
              <CategoryAccordion key={cat.id} category={cat} defaultExpanded={idx === 0}>
                {cat.items.map((item) => (
                  <ReorderItemRow
                    key={item.id}
                    item={item}
                    selected={Boolean(selected[item.id])}
                    qty={qty[item.id] ?? item.suggested_qty ?? ""}
                    onSelect={(v) => setSelected((p) => ({ ...p, [item.id]: v }))}
                    onQtyChange={(v) => setQty((p) => ({ ...p, [item.id]: v }))}
                  />
                ))}
              </CategoryAccordion>
            ))
          )}
        </SectionCard>
        </Stack>
      ) : null}

      {subTab === 1 ? (
        <SectionCard title={copy.pendingOrders} subtitle={copy.pendingNote}>
          <Button variant="contained" sx={{ mb: 2 }} onClick={() => setCreateOpen(true)}>{copy.createPurchase}</Button>
          {(orders || []).filter((o) => ["ORDERED", "PARTIALLY_RECEIVED", "DRAFT"].includes(o.status)).map((o) => (
            <Box key={o.id} sx={{ p: 2, mb: 1.5, borderRadius: 2, border: "1px solid", borderColor: "divider" }}>
              <Stack direction="row" justifyContent="space-between" alignItems="flex-start" flexWrap="wrap" gap={1}>
                <Box>
                  <Typography fontWeight={700}>#{o.id} · {o.vendor_display_name || o.vendor_name || copy.noVendor}</Typography>
                  <Typography variant="body2" color="text.secondary">{formatDate(o.order_date)} · {formatCurrency(o.grand_total)}</Typography>
                  <Stack direction="row" spacing={1} sx={{ mt: 0.5 }}>
                    <OrderStatusBadge status={o.status} />
                    {o.qty_outstanding_total > 0 ? (
                      <Chip size="small" label={fill(copy.outstandingQty, { qty: o.qty_outstanding_total })} variant="outlined" />
                    ) : null}
                  </Stack>
                </Box>
                <Stack direction="row" spacing={1}>
                  <Button size="small" variant="outlined" onClick={async () => {
                    try {
                      await duplicateInventoryOrder(o.id);
                      onMessage?.({ type: "success", text: copy.duplicated });
                      await load();
                    } catch (e) {
                      onMessage?.({ type: "error", text: shownError(locale, e, copy.saveFailed) });
                    }
                  }}>{copy.duplicate}</Button>
                  {o.status === "ORDERED" || o.status === "PARTIALLY_RECEIVED" ? (
                    <Button size="small" variant="contained" onClick={() => setReceiveOrder(o)}>{copy.receive}</Button>
                  ) : null}
                </Stack>
              </Stack>
              <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 1 }}>
                {fill(copy.moneyLine, {
                  subtotal: formatCurrency(o.subtotal),
                  tax: formatCurrency(o.tax),
                  shipping: formatCurrency(o.shipping_charge),
                  grand: formatCurrency(o.grand_total),
                })}
                · {fill(copy.receivedOf, { got: o.qty_received_total ?? 0, ordered: o.qty_ordered_total ?? 0 })}
              </Typography>
              {(o.lines || []).map((ln) => (
                <Typography key={ln.id} variant="body2" sx={{ mt: 0.5 }}>
                  {fill(copy.lineReceipt, {
                    name: ln.item_name,
                    ordered: ln.qty_ordered,
                    received: ln.qty_received,
                    cost: formatCurrency(ln.unit_cost),
                  })}
                </Typography>
              ))}
            </Box>
          ))}
        </SectionCard>
      ) : null}

      {subTab === 2 ? (
        <Stack spacing={2}>
          <SectionCard title={copy.purchaseHistory} subtitle={copy.historyNote}>
            {(orders || []).filter((o) => o.status === "RECEIVED" || o.status === "CANCELLED").map((o) => (
              <Stack key={o.id} direction="row" justifyContent="space-between" sx={{ py: 1, borderBottom: "1px solid", borderColor: "divider" }}>
                <Typography variant="body2">{o.internal_number || `#${o.id}`} · {o.vendor_display_name || o.vendor_name || copy.vendor} · {formatDate(o.order_date)}</Typography>
                <Typography variant="body2">{formatCurrency(o.grand_total)}</Typography>
              </Stack>
            ))}
          </SectionCard>
          <AdjustmentsPanel items={items} onRefresh={onRefresh} onMessage={onMessage} />
        </Stack>
      ) : null}

      <CreateOrderDialog
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        vendors={vendors}
        suggestions={selectedSuggestions.length ? selectedSuggestions : suggestions}
        onSaved={async () => {
          onMessage?.({ type: "success", text: copy.orderCreated });
          await load();
          onRefresh?.();
        }}
      />

      <RestockDialog
        open={restockOpen}
        onClose={() => setRestockOpen(false)}
        vendors={vendors}
        items={items}
        onSaved={async () => {
          onMessage?.({ type: "success", text: copy.purchaseSaved });
          await load();
          onRefresh?.();
        }}
      />

      <ReceiveOrderDialog
        order={receiveOrder}
        open={Boolean(receiveOrder)}
        onClose={() => setReceiveOrder(null)}
        onMessage={onMessage}
        onSaved={async () => {
          await load();
          onRefresh?.();
        }}
      />
    </Box>
  );
}
