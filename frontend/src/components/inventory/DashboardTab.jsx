import { useMemo } from "react";
import { Box, Button, Chip, Grid, Stack, Typography } from "@mui/material";
import { LoadingBlock, SectionCard, SummaryStatCard } from "./InventoryShared";
import { formatCurrency, formatDateTime } from "../../utils/inventoryHelpers";
import { itemIsLow, itemIsOut } from "../../utils/inventoryFloorHelpers";
import { useI18n } from "../../i18n/I18nContext";
import { fill, invCopy } from "./inventoryCopy";

function stockKey(item) {
  const status = String(item.stock_status || "").toUpperCase();
  if (status === "NOT_COUNTED") return "notCounted";
  if (status === "OUT" || itemIsOut(item)) return "out";
  if (status === "LOW" || itemIsLow(item)) return "low";
  return "ok";
}

function checkLine(check, noneYet) {
  if (!check) return noneYet;
  const when = formatDateTime(check.submitted_at || check.check_date);
  const who = check.checked_by_name || check.submitted_by;
  return `${when}${who ? ` · ${who}` : ""}`;
}

export default function DashboardTab({
  dashboard,
  items,
  suggestions,
  orders,
  latestCheck,
  loading,
  onRefresh,
  onOpenCheck,
  onOpenOrders,
  onOpenInvoices,
  allowPurchases = true,
  allowInvoices = true,
}) {
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const attention = useMemo(() => (items || []).filter((i) => i.is_active !== false && (itemIsOut(i) || itemIsLow(i) || stockKey(i) === "notCounted")).slice(0, 8), [items]);
  const pending = useMemo(() => (orders || []).filter((o) => o.status === "ORDERED" || o.status === "PARTIALLY_RECEIVED").slice(0, 5), [orders]);
  const kpis = dashboard?.kpis || dashboard || {};
  if (loading && !dashboard) return <LoadingBlock />;

  return (
    <Stack spacing={2}>
      <Stack direction="row" justifyContent="space-between" alignItems="center" flexWrap="wrap" gap={1}>
        <Box>
          <Typography variant="body2" color="text.secondary">
            {copy.lastFull}: {checkLine(kpis.last_full_check || latestCheck, copy.noneYet)}
          </Typography>
          <Typography variant="body2" color="text.secondary">
            {copy.lastQuick}: {checkLine(kpis.last_quick_check, copy.noneYet)}
          </Typography>
        </Box>
        <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
          <Button variant="contained" onClick={() => onOpenCheck?.("FULL")}>{copy.fullCheck}</Button>
          <Button variant="outlined" onClick={() => onOpenCheck?.("QUICK")}>{copy.quickCheck}</Button>
          {allowPurchases ? <Button variant="outlined" onClick={() => onOpenOrders?.("order")}>{copy.shopping}</Button> : null}
          {allowPurchases ? <Button variant="outlined" onClick={() => onOpenOrders?.("restock")}>{copy.restock}</Button> : null}
          {allowInvoices ? <Button variant="outlined" onClick={() => onOpenInvoices?.()}>{copy.uploadInvoice}</Button> : null}
        </Stack>
      </Stack>

      <Grid container spacing={1.5}>
        {[
          [copy.lowStock, kpis.items_low ?? 0, allowPurchases ? () => onOpenOrders?.("order") : () => onOpenCheck?.("FULL"), "warning.main"],
          [copy.outOfStock, kpis.items_out ?? 0, allowPurchases ? () => onOpenOrders?.("order") : () => onOpenCheck?.("FULL"), "error.main"],
          [copy.notCounted, kpis.items_not_counted ?? 0, () => onOpenCheck?.("FULL"), "text.secondary"],
          [copy.toOrder, kpis.need_ordering ?? suggestions?.length ?? 0, allowPurchases ? () => onOpenOrders?.("order") : null, "primary.main"],
          [copy.pendingDeliveries, kpis.pending_purchase_orders ?? pending.length, allowPurchases ? () => onOpenOrders?.("pending") : null, "info.main"],
          [copy.spentMonth, formatCurrency(kpis.this_month_purchases ?? 0), allowInvoices ? () => onOpenInvoices?.() : null, "success.main"],
          [copy.rinseNotSubmitted, formatCurrency(kpis.rinse_not_submitted ?? 0), allowInvoices ? () => onOpenInvoices?.() : null, "warning.main"],
          [copy.rinseAwaiting, formatCurrency(kpis.rinse_awaiting ?? 0), allowInvoices ? () => onOpenInvoices?.() : null, "warning.main"],
        ].map(([label, value, onClick, color]) => (
          <Grid size={{ xs: 6, sm: 4, md: 3 }} key={label}>
            <SummaryStatCard label={label} value={value} color={color} onClick={onClick} />
          </Grid>
        ))}
      </Grid>

      <Grid container spacing={2}>
        <Grid size={{ xs: 12, md: 6 }}>
          <SectionCard title={copy.needsAttention}>
            {attention.length === 0 ? <Typography variant="body2" color="text.secondary">{copy.nothingAttention}</Typography> : attention.map((item) => (
              <Stack key={item.id} direction="row" justifyContent="space-between" sx={{ py: 0.75 }}>
                <Typography variant="body2">{item.name || item.item_name}</Typography>
                <Chip size="small" label={copy[stockKey(item)]} />
              </Stack>
            ))}
          </SectionCard>
        </Grid>
        {allowPurchases ? <Grid size={{ xs: 12, md: 6 }}>
          <SectionCard title={copy.shopping} action={<Button size="small" onClick={() => onOpenOrders?.("order")}>{copy.open}</Button>}>
            {(suggestions || []).slice(0, 6).map((item) => (
              <Typography key={item.id} variant="body2" sx={{ py: 0.4 }}>
                {fill(copy.orderLine, { name: item.name || item.item_name, qty: item.suggested_qty ?? item.suggested_order_qty ?? "—", unit: item.purchase_unit || item.unit || "" })}
              </Typography>
            ))}
            {(suggestions || []).length === 0 ? <Typography variant="body2" color="text.secondary">{copy.noPurchases}</Typography> : null}
          </SectionCard>
        </Grid> : null}
        {allowPurchases ? <Grid size={{ xs: 12, md: 6 }}>
          <SectionCard title={copy.pendingDeliveries}>
            {pending.length === 0 ? <Typography variant="body2" color="text.secondary">{copy.noDeliveries}</Typography> : pending.map((order) => (
              <Typography key={order.id} variant="body2" sx={{ py: 0.4 }}>
                {order.vendor_display_name || order.vendor_name || copy.vendor} · {order.internal_number || `#${order.id}`}
              </Typography>
            ))}
          </SectionCard>
        </Grid> : null}
        {allowPurchases ? <Grid size={{ xs: 12, md: 6 }}>
          <SectionCard title={copy.recentPurchases} action={<Button size="small" onClick={onRefresh}>{copy.refresh}</Button>}>
            {(orders || []).slice(0, 5).map((order) => (
              <Typography key={order.id} variant="body2" sx={{ py: 0.4 }}>
                {order.vendor_display_name || order.vendor_name || copy.vendor} · {formatCurrency(order.grand_total)}
              </Typography>
            ))}
          </SectionCard>
        </Grid> : null}
      </Grid>
    </Stack>
  );
}
