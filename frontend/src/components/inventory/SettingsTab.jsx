import { useEffect, useState } from "react";
import {
  Box,
  Button,
  Checkbox,
  Chip,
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
  createBagSale,
  createInventoryAdjustment,
  createInventoryCategory,
  createInventoryItem,
  createInventoryVendor,
  getBagSales,
  getInventoryItemHistory,
  getInventoryItems,
  deleteInventoryItem,
  removeInventoryItem,
  saveInventoryBagPrice,
  saveInventoryQuickCheck,
  saveInventoryVarianceThreshold,
  updateInventoryCategory,
  updateInventoryItem,
  updateInventoryVendor,
} from "../../api";
import {
  ADJUSTMENT_REASON_LABELS,
  STATUS_LEVEL_LABELS,
  TRACKING_MODE_LABELS,
  canManageInventorySettings,
} from "../../utils/inventoryRoleHelpers";
import { CurrencyField, QtyStepper, SectionCard } from "./InventoryShared";
import { emptyItemForm, formatCurrency, formatDateTime, INV_INPUT_SX } from "../../utils/inventoryHelpers";
import ItemMaster from "./ItemMaster";
import CatalogReview from "./CatalogReview";
import { useI18n } from "../../i18n/I18nContext";
import { fill, invCopy, shownError, statusLabel } from "./inventoryCopy";
import { businessTodayYmd } from "../../utils/businessTime";

function CategoriesPanel({ categories, onRefresh, onMessage }) {
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const [form, setForm] = useState({ name: "", sort_order: "", is_active: true });
  const [edit, setEdit] = useState(null);

  const onSave = async () => {
    try {
      const payload = edit
        ? { id: edit.id, name: edit.name, sort_order: Number(edit.sort_order || 0), is_active: edit.is_active }
        : { ...form, sort_order: Number(form.sort_order || 0) };
      if (edit) await updateInventoryCategory(payload);
      else await createInventoryCategory(payload);
      setForm({ name: "", sort_order: "", is_active: true });
      setEdit(null);
      onMessage?.({ type: "success", text: copy.categorySaved });
      onRefresh?.();
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.saveFailed) });
    }
  };

  return (
    <SectionCard title={copy.categories}>
      <Grid container spacing={1.5} sx={{ mb: 2 }}>
        <Grid size={{ xs: 12, sm: 5 }}>
          <TextField label={copy.categoryName} fullWidth value={edit?.name ?? form.name} onChange={(e) => edit ? setEdit({ ...edit, name: e.target.value }) : setForm((p) => ({ ...p, name: e.target.value }))} sx={INV_INPUT_SX} />
        </Grid>
        <Grid size={{ xs: 6, sm: 3 }}>
          <TextField label={copy.sortOrder} type="number" fullWidth value={edit?.sort_order ?? form.sort_order} onChange={(e) => edit ? setEdit({ ...edit, sort_order: e.target.value }) : setForm((p) => ({ ...p, sort_order: e.target.value }))} sx={INV_INPUT_SX} />
        </Grid>
        <Grid size={{ xs: 6, sm: 2 }}>
          <FormControlLabel
            control={<Checkbox checked={edit?.is_active ?? form.is_active} onChange={(e) => edit ? setEdit({ ...edit, is_active: e.target.checked }) : setForm((p) => ({ ...p, is_active: e.target.checked }))} />}
            label={copy.active}
          />
        </Grid>
        <Grid size={{ xs: 12, sm: 2 }}>
          <Button variant="contained" fullWidth onClick={onSave} sx={{ height: "100%" }}>
            {edit ? copy.update : copy.add}
          </Button>
        </Grid>
      </Grid>
      {edit ? <Button size="small" onClick={() => setEdit(null)} sx={{ mb: 1 }}>{copy.cancelEdit}</Button> : null}
      {(categories || []).map((c) => (
        <Stack key={c.id} direction="row" justifyContent="space-between" alignItems="center" sx={{ py: 1, borderBottom: "1px solid", borderColor: "divider" }}>
          <Typography variant="body2">{fill(copy.sortLine, { name: c.name, order: c.sort_order, state: c.is_active ? copy.active : copy.inactive })}</Typography>
          <Button size="small" onClick={() => setEdit({ ...c, is_active: Boolean(c.is_active) })}>{copy.edit}</Button>
        </Stack>
      ))}
    </SectionCard>
  );
}

function VendorsPanel({ vendors, onRefresh, onMessage }) {
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const [form, setForm] = useState({ name: "", phone: "", email: "", payment_method: "", notes: "" });
  const [edit, setEdit] = useState(null);

  const onSave = async () => {
    try {
      const payload = edit ? { ...edit } : { ...form };
      if (edit) await updateInventoryVendor(payload);
      else await createInventoryVendor(payload);
      setForm({ name: "", phone: "", email: "", payment_method: "", notes: "" });
      setEdit(null);
      onMessage?.({ type: "success", text: copy.vendorSaved });
      onRefresh?.();
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.saveFailed) });
    }
  };

  return (
    <SectionCard title={copy.vendors}>
      <Grid container spacing={1.5} sx={{ mb: 2 }}>
        <Grid size={{ xs: 12, sm: 4 }}>
          <TextField label={copy.vendorName} fullWidth value={edit?.name ?? form.name} onChange={(e) => edit ? setEdit({ ...edit, name: e.target.value }) : setForm((p) => ({ ...p, name: e.target.value }))} sx={INV_INPUT_SX} />
        </Grid>
        <Grid size={{ xs: 6, sm: 3 }}>
          <TextField label={copy.phone} fullWidth value={edit?.phone ?? form.phone} onChange={(e) => edit ? setEdit({ ...edit, phone: e.target.value }) : setForm((p) => ({ ...p, phone: e.target.value }))} sx={INV_INPUT_SX} />
        </Grid>
        <Grid size={{ xs: 6, sm: 3 }}>
          <TextField label={copy.email} fullWidth value={edit?.email ?? form.email} onChange={(e) => edit ? setEdit({ ...edit, email: e.target.value }) : setForm((p) => ({ ...p, email: e.target.value }))} sx={INV_INPUT_SX} />
        </Grid>
        <Grid size={{ xs: 12, sm: 2 }}>
          <Button variant="contained" fullWidth onClick={onSave} sx={{ height: "100%" }}>
            {edit ? copy.update : copy.add}
          </Button>
        </Grid>
      </Grid>
      {edit ? <Button size="small" onClick={() => setEdit(null)} sx={{ mb: 1 }}>{copy.cancelEdit}</Button> : null}
      {(vendors || []).map((v) => (
        <Stack key={v.id} direction="row" justifyContent="space-between" sx={{ py: 1, borderBottom: "1px solid", borderColor: "divider" }}>
          <Typography variant="body2">{v.name}{v.phone ? ` · ${v.phone}` : ""}</Typography>
          <Button size="small" onClick={() => setEdit(v)}>{copy.edit}</Button>
        </Stack>
      ))}
    </SectionCard>
  );
}

function ItemsPanel({ items, categories, vendors, onRefresh, onMessage }) {
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const [form, setForm] = useState(emptyItemForm());
  const [edit, setEdit] = useState(null);
  const [allItems, setAllItems] = useState(items || []);
  const [showInactive, setShowInactive] = useState(true);

  const loadItems = async () => {
    try {
      const res = await getInventoryItems({ active_only: "0" });
      setAllItems(res?.data || []);
    } catch (e) {
      console.error(e);
      setAllItems(items || []);
    }
  };

  useEffect(() => {
    loadItems();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [items]);

  const onSave = async () => {
    try {
      const src = edit || form;
      const isStatus = String(src.tracking_mode || "QUANTITY").toUpperCase() === "STATUS";
      const payload = {
        ...src,
        id: edit?.id,
        name: src.name,
        category_id: Number(src.category_id),
        default_vendor_id: src.default_vendor_id || null,
        reorder_level: Number(src.reorder_level || 0),
        suggested_order_qty: Number(src.suggested_order_qty || 0),
        default_unit_cost: Number(src.default_unit_cost || 0),
        current_on_hand: isStatus ? 0 : Number(src.current_on_hand || 0),
        target_stock: Number(src.target_stock || 0),
        pack_size: Number(src.pack_size || 1),
        tracking_mode: isStatus ? "STATUS" : "QUANTITY",
        status_level: isStatus ? (src.status_level || null) : null,
        is_active: Boolean(src.is_active !== false),
        track_weekly_check: Boolean(src.track_weekly_check),
        include_quick_check: Boolean(src.include_quick_check),
        rinse_eligible: Boolean(src.rinse_eligible),
        track_retail_sale: Boolean(src.track_retail_sale),
        purchase_unit: src.purchase_unit || src.unit,
        stock_unit: src.stock_unit || src.unit,
        inventory_type: src.inventory_type || "CONSUMABLE",
        status_low_qty: Number(src.status_low_qty || 0),
        status_out_qty: Number(src.status_out_qty || 0),
        allow_partial: Boolean(src.allow_partial),
      };
      if (edit) await updateInventoryItem(payload);
      else await createInventoryItem(payload);
      setForm(emptyItemForm());
      setEdit(null);
      onMessage?.({ type: "success", text: copy.itemSaved });
      await loadItems();
      onRefresh?.();
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.saveFailed) });
    }
  };

  const onRemove = async (id) => {
    try {
      await removeInventoryItem(id);
      onMessage?.({ type: "success", text: copy.itemDeactivated });
      await loadItems();
      onRefresh?.();
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.removeFailed) });
    }
  };

  const onDelete = async (id) => {
    if (!window.confirm(copy.deletePermanent)) return;
    try {
      await deleteInventoryItem(id);
      onMessage?.({ type: "success", text: copy.itemDeleted });
      await loadItems();
      onRefresh?.();
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.deleteFailed) });
    }
  };

  const f = edit || form;
  const setF = edit ? setEdit : setForm;
  const isStatus = String(f.tracking_mode || "QUANTITY").toUpperCase() === "STATUS";
  const visibleItems = (allItems || []).filter((i) => showInactive || i.is_active !== false);

  return (
    <SectionCard title={copy.items}>
      <Grid container spacing={1.5} sx={{ mb: 2 }}>
        <Grid size={{ xs: 12 }}>
          <TextField label={copy.name} fullWidth value={f.name} onChange={(e) => setF((p) => ({ ...p, name: e.target.value }))} sx={INV_INPUT_SX} />
        </Grid>
        <Grid size={{ xs: 12, sm: 6 }}>
          <TextField select label={copy.category} fullWidth value={f.category_id} onChange={(e) => setF((p) => ({ ...p, category_id: e.target.value }))} sx={INV_INPUT_SX}>
            <MenuItem value="">{copy.selectOption}</MenuItem>
            {(categories || []).map((c) => <MenuItem key={c.id} value={String(c.id)}>{c.name}</MenuItem>)}
          </TextField>
        </Grid>
        <Grid size={{ xs: 6, sm: 3 }}>
          <TextField label={copy.unit} fullWidth value={f.unit} onChange={(e) => setF((p) => ({ ...p, unit: e.target.value }))} sx={INV_INPUT_SX} />
        </Grid>
        <Grid size={{ xs: 6, sm: 3 }}>
          <TextField label="SKU" fullWidth value={f.sku || ""} onChange={(e) => setF((p) => ({ ...p, sku: e.target.value }))} sx={INV_INPUT_SX} />
        </Grid>
        <Grid size={{ xs: 12, sm: 6 }}>
          <TextField select label={copy.defaultVendor} fullWidth value={f.default_vendor_id || ""} onChange={(e) => setF((p) => ({ ...p, default_vendor_id: e.target.value }))} sx={INV_INPUT_SX}>
            <MenuItem value="">{copy.noneOption}</MenuItem>
            {(vendors || []).map((v) => <MenuItem key={v.id} value={String(v.id)}>{v.name}</MenuItem>)}
          </TextField>
        </Grid>
        <Grid size={{ xs: 12, sm: 6 }}>
          <TextField
            select
            label={copy.tracking}
            fullWidth
            value={f.tracking_mode || "QUANTITY"}
            onChange={(e) => setF((p) => ({
              ...p,
              tracking_mode: e.target.value,
              status_level: e.target.value === "STATUS" ? (p.status_level || "OK") : p.status_level,
            }))}
            sx={INV_INPUT_SX}
            helperText={isStatus ? copy.trackingStatusHelp : copy.trackingQtyHelp}
          >
            {Object.keys(TRACKING_MODE_LABELS).map((k) => (
              <MenuItem key={k} value={k}>{k === "STATUS" ? copy.trackingStatusMode : copy.trackingQtyMode}</MenuItem>
            ))}
          </TextField>
        </Grid>

        {isStatus ? (
          <>
            <Grid size={{ xs: 12, sm: 6 }}>
              <TextField
                select
                label={copy.currentStatus}
                fullWidth
                value={f.status_level || "OK"}
                onChange={(e) => setF((p) => ({ ...p, status_level: e.target.value }))}
                sx={INV_INPUT_SX}
              >
                {Object.keys(STATUS_LEVEL_LABELS).map((k) => (
                  <MenuItem key={k} value={k}>{statusLabel(locale, k)}</MenuItem>
                ))}
              </TextField>
            </Grid>
            <Grid size={{ xs: 6, sm: 3 }}>
              <TextField label={copy.suggestedQty} type="number" fullWidth value={f.suggested_order_qty} onChange={(e) => setF((p) => ({ ...p, suggested_order_qty: e.target.value }))} sx={INV_INPUT_SX} helperText={copy.usedWhenLow} />
            </Grid>
            <Grid size={{ xs: 6, sm: 3 }}>
              <TextField label={copy.unitCost} type="number" fullWidth value={f.default_unit_cost} onChange={(e) => setF((p) => ({ ...p, default_unit_cost: e.target.value }))} sx={INV_INPUT_SX} />
            </Grid>
          </>
        ) : (
          <>
            <Grid size={{ xs: 6, sm: 3 }}>
              <TextField label={copy.packSize} type="number" fullWidth value={f.pack_size ?? 1} onChange={(e) => setF((p) => ({ ...p, pack_size: e.target.value }))} sx={INV_INPUT_SX} />
            </Grid>
            <Grid size={{ xs: 6, sm: 3 }}>
              <TextField label={copy.targetStock} type="number" fullWidth value={f.target_stock ?? ""} onChange={(e) => setF((p) => ({ ...p, target_stock: e.target.value }))} sx={INV_INPUT_SX} />
            </Grid>
            <Grid size={{ xs: 6, sm: 3 }}>
              <TextField label={copy.reorderLevel} type="number" fullWidth value={f.reorder_level} onChange={(e) => setF((p) => ({ ...p, reorder_level: e.target.value }))} sx={INV_INPUT_SX} />
            </Grid>
            <Grid size={{ xs: 6, sm: 3 }}>
              <TextField label={copy.suggestedQty} type="number" fullWidth value={f.suggested_order_qty} onChange={(e) => setF((p) => ({ ...p, suggested_order_qty: e.target.value }))} sx={INV_INPUT_SX} />
            </Grid>
            <Grid size={{ xs: 12, sm: 6 }}>
              <TextField label={copy.unitCost} type="number" fullWidth value={f.default_unit_cost} onChange={(e) => setF((p) => ({ ...p, default_unit_cost: e.target.value }))} sx={INV_INPUT_SX} />
            </Grid>
            {!edit ? (
              <Grid size={{ xs: 12, sm: 6 }}>
                <QtyStepper
                  label={copy.onHand}
                  value={f.current_on_hand === "" || f.current_on_hand == null ? "0" : String(f.current_on_hand)}
                  onChange={(v) => setF((p) => ({ ...p, current_on_hand: v }))}
                />
              </Grid>
            ) : null}
          </>
        )}

        <Grid size={{ xs: 12 }}>
          <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
            <FormControlLabel
              control={<Checkbox checked={f.is_active !== false} onChange={(e) => setF((p) => ({ ...p, is_active: e.target.checked }))} />}
              label={copy.active}
            />
            <FormControlLabel control={<Checkbox checked={f.track_weekly_check} onChange={(e) => setF((p) => ({ ...p, track_weekly_check: e.target.checked }))} />} label={copy.includeFull} />
            <FormControlLabel control={<Checkbox checked={Boolean(f.include_quick_check)} onChange={(e) => setF((p) => ({ ...p, include_quick_check: e.target.checked }))} />} label={copy.includeQuick} />
            <FormControlLabel control={<Checkbox checked={Boolean(f.rinse_eligible)} onChange={(e) => setF((p) => ({ ...p, rinse_eligible: e.target.checked }))} />} label={copy.rinseEligible} />
            <FormControlLabel control={<Checkbox checked={f.track_retail_sale} onChange={(e) => setF((p) => ({ ...p, track_retail_sale: e.target.checked }))} />} label={copy.retailSale} />
          </Stack>
        </Grid>
        <Grid size={{ xs: 6, sm: 3 }}>
          <TextField select label={copy.type} fullWidth value={f.inventory_type || "CONSUMABLE"} onChange={(e) => setF((p) => ({ ...p, inventory_type: e.target.value }))} sx={INV_INPUT_SX}>
            <MenuItem value="CONSUMABLE">{copy.consumable}</MenuItem>
            <MenuItem value="REUSABLE">{copy.reusable}</MenuItem>
            <MenuItem value="DURABLE">{copy.durable}</MenuItem>
          </TextField>
        </Grid>
        <Grid size={{ xs: 6, sm: 3 }}>
          <TextField label={copy.purchaseUnit} fullWidth value={f.purchase_unit || ""} onChange={(e) => setF((p) => ({ ...p, purchase_unit: e.target.value }))} sx={INV_INPUT_SX} />
        </Grid>
        <Grid size={{ xs: 6, sm: 3 }}>
          <TextField label={copy.stockUnit} fullWidth value={f.stock_unit || ""} onChange={(e) => setF((p) => ({ ...p, stock_unit: e.target.value }))} sx={INV_INPUT_SX} />
        </Grid>
        <Grid size={{ xs: 6, sm: 3 }}>
          <TextField label={copy.buyWhenLow} type="number" fullWidth value={f.status_low_qty || ""} onChange={(e) => setF((p) => ({ ...p, status_low_qty: e.target.value }))} sx={INV_INPUT_SX} />
        </Grid>
        <Grid size={{ xs: 12 }}>
          <TextField label={copy.notes} fullWidth value={f.notes} onChange={(e) => setF((p) => ({ ...p, notes: e.target.value }))} sx={INV_INPUT_SX} />
        </Grid>
        <Grid size={{ xs: 12 }}>
          <Stack direction={{ xs: "column", sm: "row" }} spacing={1}>
            <Button variant="contained" size="large" fullWidth={false} sx={{ minHeight: 48, width: { xs: "100%", sm: "auto" } }} onClick={onSave}>
              {edit ? copy.updateItem : copy.addItem}
            </Button>
            {edit ? <Button size="large" sx={{ minHeight: 48 }} onClick={() => setEdit(null)}>{copy.cancel}</Button> : null}
          </Stack>
        </Grid>
      </Grid>

      <FormControlLabel
        sx={{ mb: 1 }}
        control={<Checkbox checked={showInactive} onChange={(e) => setShowInactive(e.target.checked)} />}
        label={copy.showInactive}
      />

      {visibleItems.map((i) => {
        const inactive = i.is_active === false;
        const statusMode = String(i.tracking_mode || "QUANTITY").toUpperCase() === "STATUS";
        return (
          <Stack
            key={i.id}
            direction={{ xs: "column", sm: "row" }}
            justifyContent="space-between"
            alignItems={{ xs: "stretch", sm: "center" }}
            spacing={1}
            sx={{ py: 1.25, borderBottom: "1px solid", borderColor: "divider", opacity: inactive ? 0.65 : 1 }}
          >
            <Box>
              <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                <Typography variant="body2" fontWeight={600}>{i.name || i.item_name}</Typography>
                {inactive ? <Chip size="small" label={copy.inactive} /> : null}
                {statusMode ? <Chip size="small" color="info" variant="outlined" label={copy.status} /> : null}
              </Stack>
              <Typography variant="caption" color="text.secondary">
                {i.category_name} · {i.unit}
                {statusMode
                  ? ` · ${statusLabel(locale, i.status_level || "OK")}`
                  : ` · ${copy.qtyPrefix} ${Number(i.current_on_hand ?? 0)}`}
                {i.avg_weekly_usage ? ` · ~${i.avg_weekly_usage}/wk` : ""}
              </Typography>
            </Box>
            <Stack direction="row" spacing={1}>
              <Button
                size="large"
                sx={{ minHeight: 44, flex: { xs: 1, sm: "none" } }}
                onClick={() => setEdit({
                  ...i,
                  name: i.name || i.item_name,
                  category_id: String(i.category_id || ""),
                  default_vendor_id: i.default_vendor_id ? String(i.default_vendor_id) : "",
                  reorder_level: i.reorder_level ?? "",
                  suggested_order_qty: i.suggested_order_qty ?? "",
                  default_unit_cost: i.default_unit_cost ?? "",
                  current_on_hand: i.current_on_hand ?? "",
                  target_stock: i.target_stock ?? "",
                  pack_size: i.pack_size ?? 1,
                  tracking_mode: i.tracking_mode || "QUANTITY",
                  status_level: i.status_level || "OK",
                  is_active: i.is_active !== false,
                  track_weekly_check: i.track_weekly_check !== false,
                  track_retail_sale: Boolean(i.track_retail_sale),
                })}
              >
                {copy.edit}
              </Button>
              {!inactive ? (
                <Button size="large" color="error" sx={{ minHeight: 44, flex: { xs: 1, sm: "none" } }} onClick={() => onRemove(i.id)}>
                  {copy.deactivate}
                </Button>
              ) : null}
              <Button size="large" sx={{ minHeight: 44 }} onClick={() => onDelete(i.id)}>{copy.delete}</Button>
            </Stack>
          </Stack>
        );
      })}
    </SectionCard>
  );
}

function PricingPanel({ bagPrice, onRefresh, onMessage, user }) {
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const [price, setPrice] = useState(bagPrice ?? 10);
  const [sales, setSales] = useState([]);
  const [saleForm, setSaleForm] = useState({
    sale_date: businessTodayYmd(),
    customer_name: "",
    sale_type: "DROP_OFF",
    qty: 1,
    amount_paid: "",
  });

  const loadSales = async () => {
    try {
      const res = await getBagSales();
      setSales(res?.data || []);
    } catch (e) {
      console.error(e);
    }
  };

  useEffect(() => {
    loadSales();
  }, []);

  const onSavePrice = async () => {
    try {
      await saveInventoryBagPrice({ bag_default_price: Number(price || 0) });
      onMessage?.({ type: "success", text: copy.priceSaved });
      onRefresh?.();
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.saveFailed) });
    }
  };

  const onSaveSale = async () => {
    try {
      const payload = {
        ...saleForm,
        qty: Number(saleForm.qty),
        amount_paid: saleForm.amount_paid || (Number(price || 0) * Number(saleForm.qty)).toFixed(2),
      };
      await createBagSale(payload);
      setSaleForm({ sale_date: businessTodayYmd(), customer_name: "", sale_type: "DROP_OFF", qty: 1, amount_paid: "" });
      onMessage?.({ type: "success", text: copy.saleSaved });
      await loadSales();
      onRefresh?.();
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.saleFailed) });
    }
  };

  return (
    <Stack spacing={2}>
      <SectionCard title={copy.bagPricing}>
        <Stack direction={{ xs: "column", sm: "row" }} spacing={1.5} alignItems={{ sm: "center" }}>
          <CurrencyField label={copy.defaultBagPrice} value={price} onChange={(e) => setPrice(e.target.value)} sx={{ maxWidth: 280 }} />
          <Button variant="contained" onClick={onSavePrice}>{copy.savePrice}</Button>
        </Stack>
      </SectionCard>

      <SectionCard title={copy.retailSales}>
        <Grid container spacing={1.5} sx={{ mb: 2 }}>
          <Grid size={{ xs: 6, sm: 3 }}>
            <TextField label={copy.saleDate} type="date" fullWidth InputLabelProps={{ shrink: true }} value={saleForm.sale_date} onChange={(e) => setSaleForm((p) => ({ ...p, sale_date: e.target.value }))} sx={INV_INPUT_SX} />
          </Grid>
          <Grid size={{ xs: 6, sm: 3 }}>
            <TextField label={copy.customer} fullWidth value={saleForm.customer_name} onChange={(e) => setSaleForm((p) => ({ ...p, customer_name: e.target.value }))} sx={INV_INPUT_SX} />
          </Grid>
          <Grid size={{ xs: 6, sm: 2 }}>
            <TextField select label={copy.type} fullWidth value={saleForm.sale_type} onChange={(e) => setSaleForm((p) => ({ ...p, sale_type: e.target.value }))} sx={INV_INPUT_SX}>
              <MenuItem value="DROP_OFF">{copy.dropOff}</MenuItem>
              <MenuItem value="PICKUP_DELIVERY">{copy.pickupDelivery}</MenuItem>
            </TextField>
          </Grid>
          <Grid size={{ xs: 4, sm: 1 }}>
            <TextField label={copy.qty} type="number" fullWidth value={saleForm.qty} onChange={(e) => setSaleForm((p) => ({ ...p, qty: e.target.value }))} sx={INV_INPUT_SX} />
          </Grid>
          <Grid size={{ xs: 8, sm: 2 }}>
            <TextField label={copy.amount} type="number" fullWidth value={saleForm.amount_paid} placeholder={formatCurrency(Number(price) * Number(saleForm.qty))} onChange={(e) => setSaleForm((p) => ({ ...p, amount_paid: e.target.value }))} sx={INV_INPUT_SX} />
          </Grid>
          <Grid size={{ xs: 12, sm: 1 }}>
            <Button variant="contained" fullWidth onClick={onSaveSale} disabled={!saleForm.customer_name} sx={{ height: "100%" }}>{copy.save}</Button>
          </Grid>
        </Grid>
        {(sales || []).slice(0, 30).map((s) => (
          <Stack key={s.id} direction="row" justifyContent="space-between" sx={{ py: 0.75, borderBottom: "1px solid", borderColor: "divider" }}>
            <Typography variant="body2">{String(s.sale_date).slice(0, 10)} · {s.customer_name} · {copy.qtyPrefix} {s.qty}</Typography>
            <Typography variant="body2">{s.amount_paid || copy.notCharged}</Typography>
          </Stack>
        ))}
      </SectionCard>
    </Stack>
  );
}

const REASON_KEY = {
  DAMAGED: "reasonDamaged",
  LOST: "reasonLost",
  EMPLOYEE_USE: "reasonEmployee",
  CUSTOMER_USE: "reasonCustomer",
  CORRECTION: "reasonCorrection",
  TRANSFER: "reasonTransfer",
  OTHER: "reasonOther",
};

export function AdjustmentsPanel({ items, onMessage, onRefresh }) {
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const [form, setForm] = useState({ item_id: "", qty_change: "", reason_code: "CORRECTION", reason: "" });
  const onSave = async () => {
    try {
      await createInventoryAdjustment({
        item_id: Number(form.item_id),
        qty_change: Number(form.qty_change),
        reason_code: form.reason_code,
        reason: form.reason,
      });
      setForm({ item_id: "", qty_change: "", reason_code: "CORRECTION", reason: "" });
      onMessage?.({ type: "success", text: copy.adjustmentSaved });
      onRefresh?.();
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.adjustmentFailed) });
    }
  };
  return (
    <SectionCard title={copy.adjustmentsTitle} subtitle={copy.adjustmentsNote}>
      <Grid container spacing={1.5}>
        <Grid size={{ xs: 12, sm: 5 }}>
          <TextField select label={copy.item} fullWidth value={form.item_id} onChange={(e) => setForm((p) => ({ ...p, item_id: e.target.value }))} sx={INV_INPUT_SX}>
            <MenuItem value="">{copy.selectItem}</MenuItem>
            {(items || []).map((i) => <MenuItem key={i.id} value={String(i.id)}>{i.name || i.item_name}</MenuItem>)}
          </TextField>
        </Grid>
        <Grid size={{ xs: 6, sm: 2 }}>
          <TextField label={copy.qtyChange} type="number" fullWidth value={form.qty_change} onChange={(e) => setForm((p) => ({ ...p, qty_change: e.target.value }))} sx={INV_INPUT_SX} />
        </Grid>
        <Grid size={{ xs: 6, sm: 3 }}>
          <TextField select label={copy.reason} fullWidth value={form.reason_code} onChange={(e) => setForm((p) => ({ ...p, reason_code: e.target.value }))} sx={INV_INPUT_SX}>
            {Object.keys(ADJUSTMENT_REASON_LABELS).map((k) => <MenuItem key={k} value={k}>{copy[REASON_KEY[k]] || k}</MenuItem>)}
          </TextField>
        </Grid>
        <Grid size={{ xs: 12, sm: 2 }}>
          <Button variant="contained" fullWidth onClick={onSave} sx={{ height: "100%" }} disabled={!form.item_id || !form.qty_change}>{copy.apply}</Button>
        </Grid>
      </Grid>
    </SectionCard>
  );
}

function historyLabel(copy, row, locale) {
  const label = String(row?.event_label || "");
  if (label === "Weekly Count") return copy.weeklyCount;
  if (label === "Received") return copy.receivedWord;
  if (label === "Adjustment") return copy.adjustment;
  if (label === "Bag Sale") return copy.bagSale;
  if (label === "Status Check" || label.startsWith("Status →")) {
    const code = row.status_level || label.split("→")[1]?.trim();
    return code ? `${copy.statusCheck} → ${statusLabel(locale, code)}` : copy.statusCheck;
  }
  return label;
}

function ItemHistoryPanel({ items }) {
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const [itemId, setItemId] = useState("");
  const [history, setHistory] = useState([]);
  const load = async (id) => {
    if (!id) return;
    const res = await getInventoryItemHistory(id);
    setHistory(res?.data || []);
  };
  return (
    <SectionCard title={copy.historyTitle}>
      <TextField select label={copy.item} fullWidth value={itemId} onChange={(e) => { setItemId(e.target.value); load(e.target.value); }} sx={{ mb: 2, ...INV_INPUT_SX }}>
        <MenuItem value="">{copy.selectItem}</MenuItem>
        {(items || []).map((i) => <MenuItem key={i.id} value={String(i.id)}>{i.name || i.item_name}</MenuItem>)}
      </TextField>
      {history.map((h, idx) => {
        const prev = h.previous_qty;
        const next = h.display_qty;
        const trail = prev != null && next != null ? `${prev} → ${next}` : null;
        return (
          <Typography key={idx} variant="body2" sx={{ py: 0.75, borderBottom: "1px solid", borderColor: "divider" }}>
            {formatDateTime(h.event_at)} · {h.actor || copy.someone} · {historyLabel(copy, h, locale)}
            {trail ? ` · ${trail}` : (h.qty_change != null ? ` · ${h.qty_change > 0 ? "+" : ""}${h.qty_change}` : "")}
            {h.note ? ` · ${h.note}` : ""}
          </Typography>
        );
      })}
    </SectionCard>
  );
}

function QuickCheckEditor({ items, categories, onMessage }) {
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const [picked, setPicked] = useState(() => new Set((items || []).filter((i) => i.include_quick_check).map((i) => i.id)));
  const [query, setQuery] = useState("");
  const [saving, setSaving] = useState(false);
  const q = query.trim().toLowerCase();
  const visible = (items || []).filter((i) => i.is_active !== false && (!q || String(i.name || i.item_name || "").toLowerCase().includes(q)));
  const toggle = (id) => {
    setPicked((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };
  const save = async () => {
    try {
      setSaving(true);
      await saveInventoryQuickCheck({ item_ids: [...picked] });
      onMessage?.({ type: "success", text: copy.quickSaved });
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.quickFailed) });
    } finally {
      setSaving(false);
    }
  };
  const groups = {};
  visible.forEach((item) => {
    const name = item.category_name || copy.reasonOther;
    groups[name] = groups[name] || [];
    groups[name].push(item);
  });
  const ordered = (categories || []).map((c) => c.name).filter((name) => groups[name]);
  Object.keys(groups).forEach((name) => {
    if (!ordered.includes(name)) ordered.push(name);
  });
  return (
    <SectionCard title={copy.quickCheckTitle} subtitle={copy.quickCheckNote}>
      <Stack direction={{ xs: "column", sm: "row" }} spacing={1} sx={{ mb: 1.5 }} flexWrap="wrap" useFlexGap>
        <TextField size="small" label={copy.search} value={query} onChange={(e) => setQuery(e.target.value)} sx={{ minWidth: 220, ...INV_INPUT_SX }} />
        <Button onClick={() => setPicked(new Set(visible.map((i) => i.id)))}>{copy.selectAll}</Button>
        <Button onClick={() => setPicked(new Set())}>{copy.clearAll}</Button>
        <Button variant="contained" disabled={saving} onClick={save}>{copy.saveQuick}</Button>
      </Stack>
      {ordered.map((name) => (
        <Box key={name} sx={{ mb: 1.5 }}>
          <Typography variant="caption" fontWeight={700} color="text.secondary">{name}</Typography>
          {groups[name].map((item) => (
            <FormControlLabel
              key={item.id}
              sx={{ display: "flex", ml: 0 }}
              control={<Checkbox checked={picked.has(item.id)} onChange={() => toggle(item.id)} />}
              label={item.name || item.item_name}
            />
          ))}
        </Box>
      ))}
    </SectionCard>
  );
}

export default function SettingsTab({ items, categories, vendors, bagPrice, varianceThreshold, roleTier, onRefresh, onMessage, user, hasPerm }) {
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const [subTab, setSubTab] = useState(0);
  const [threshold, setThreshold] = useState(varianceThreshold ?? 5);
  const isAdmin = canManageInventorySettings(roleTier, hasPerm);

  const onSaveThreshold = async () => {
    try {
      await saveInventoryVarianceThreshold({ variance_threshold: Number(threshold) });
      onMessage?.({ type: "success", text: copy.thresholdSaved });
      onRefresh?.();
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.saveFailed) });
    }
  };

  return (
    <Box>
      <Tabs value={subTab} onChange={(_, v) => setSubTab(v)} variant="scrollable" sx={{ mb: 2 }}>
        {isAdmin ? <Tab label={copy.items} /> : null}
        {isAdmin ? <Tab label={copy.categories} /> : null}
        {isAdmin ? <Tab label={copy.vendors} /> : null}
        {isAdmin ? <Tab label={copy.operational} /> : null}
        {!isAdmin ? <Tab label={copy.adjustmentsTitle} /> : null}
        {!isAdmin ? <Tab label={copy.historyTitle} /> : null}
      </Tabs>

      {isAdmin && subTab === 0 ? <ItemMaster items={items} categories={categories} vendors={vendors} locale={locale} onRefresh={onRefresh} onMessage={onMessage} /> : null}
      {isAdmin && subTab === 1 ? <CategoriesPanel categories={categories} onRefresh={onRefresh} onMessage={onMessage} /> : null}
      {isAdmin && subTab === 2 ? <VendorsPanel vendors={vendors} onRefresh={onRefresh} onMessage={onMessage} /> : null}
      {!isAdmin && subTab === 0 ? <AdjustmentsPanel items={items} onRefresh={onRefresh} onMessage={onMessage} /> : null}
      {!isAdmin && subTab === 1 ? <ItemHistoryPanel items={items} /> : null}
      {isAdmin && subTab === 3 ? (
        <Stack spacing={2}>
          <SectionCard title={copy.operational}>
            <TextField label={copy.varianceThreshold} type="number" value={threshold} onChange={(e) => setThreshold(e.target.value)} sx={{ maxWidth: 280, ...INV_INPUT_SX }} helperText={copy.varianceHelp} />
            <Button variant="contained" sx={{ mt: 1 }} onClick={onSaveThreshold}>{copy.saveThreshold}</Button>
          </SectionCard>
          <QuickCheckEditor items={items} categories={categories} onMessage={onMessage} />
          <PricingPanel bagPrice={bagPrice} onRefresh={onRefresh} onMessage={onMessage} user={user} />
          <AdjustmentsPanel items={items} onRefresh={onRefresh} onMessage={onMessage} />
          <ItemHistoryPanel items={items} />
          <CatalogReview onMessage={onMessage} />
        </Stack>
      ) : null}
    </Box>
  );
}
