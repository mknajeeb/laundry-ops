import { useEffect, useMemo, useState } from "react";
import {
  Autocomplete,
  Box,
  Button,
  Checkbox,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  MenuItem,
  Stack,
  Tab,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Tabs,
  TextField,
  Typography,
} from "@mui/material";
import { createInventoryItem, deleteInventoryItem, getInventoryItems, removeInventoryItem, updateInventoryItem } from "../../api";
import { emptyItemForm, INV_INPUT_SX } from "../../utils/inventoryHelpers";
import { invCopy, shownError } from "./inventoryCopy";

function stockText(item, copy) {
  if (item.stock_status === "NOT_COUNTED" || (item.balance_confirmed == null && Number(item.current_on_hand || 0) === 0 && !item.last_count_date)) {
    return copy.notCounted;
  }
  return `${item.current_on_hand ?? 0} ${item.stock_unit || item.unit || ""}`.trim();
}

function blankForm() {
  return {
    ...emptyItemForm(),
    purchase_unit: "",
    stock_unit: "",
    inventory_type: "CONSUMABLE",
    include_quick_check: false,
    rinse_eligible: false,
    status_low_qty: "",
    status_out_qty: "",
    vendor_options: [],
    catalog_status: "ACTIVE",
  };
}

export default function ItemMaster({ items, categories, vendors, locale, onRefresh, onMessage }) {
  const copy = invCopy(locale);
  const [query, setQuery] = useState("");
  const [categoryId, setCategoryId] = useState("all");
  const [vendorId, setVendorId] = useState("all");
  const [statusFilter, setStatusFilter] = useState("active");
  const [edit, setEdit] = useState(null);
  const [rows, setRows] = useState(items || []);

  const load = async () => {
    try {
      const res = await getInventoryItems({ active_only: "0", include_vendors: "1" });
      setRows(res?.data || []);
    } catch {
      setRows(items || []);
    }
  };

  useEffect(() => { load(); }, [items]);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (rows || []).filter((item) => {
      if (categoryId !== "all" && String(item.category_id) !== String(categoryId)) return false;
      if (vendorId !== "all" && String(item.default_vendor_id || "") !== String(vendorId)) return false;
      if (statusFilter === "active" && item.is_active === false) return false;
      if (statusFilter === "inactive" && item.is_active !== false) return false;
      if (statusFilter === "review" && String(item.catalog_status || "").toUpperCase() !== "REVIEW") return false;
      if (!q) return true;
      return [item.name, item.item_name, item.sku, item.category_name, item.vendor_name].join(" ").toLowerCase().includes(q);
    });
  }, [rows, query, categoryId, vendorId, statusFilter]);

  const save = async () => {
    const src = edit;
    const isStatus = String(src.tracking_mode || "QUANTITY").toUpperCase() === "STATUS";
    const payload = {
      ...src,
      name: src.name,
      category_id: Number(src.category_id),
      default_vendor_id: src.default_vendor_id || null,
      reorder_level: Number(src.reorder_level || 0),
      target_stock: Number(src.target_stock || 0),
      pack_size: Number(src.pack_size || 0),
      current_on_hand: src.current_on_hand === "" || src.current_on_hand == null ? 0 : Number(src.current_on_hand),
      tracking_mode: isStatus ? "STATUS" : "QUANTITY",
      status_level: isStatus ? (src.status_level || null) : null,
      purchase_unit: src.purchase_unit || src.unit,
      stock_unit: src.stock_unit || src.unit,
      unit: src.stock_unit || src.unit || "unit",
      vendor_options: (src.vendor_options || []).filter((row) => row.vendor_id && String(row.vendor_id) !== String(src.default_vendor_id || "")),
    };
    try {
      if (src.id) await updateInventoryItem(payload);
      else await createInventoryItem(payload);
      setEdit(null);
      onMessage?.({ type: "success", text: copy.save });
      await load();
      onRefresh?.();
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.saveFailed) });
    }
  };

  const deactivate = async (item) => {
    try {
      if (item.is_active === false) {
        await updateInventoryItem({ ...item, name: item.name || item.item_name, is_active: true });
      } else {
        await removeInventoryItem(item.id);
      }
      onRefresh?.();
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.updateFailed) });
    }
  };

  const remove = async (item) => {
    if (!window.confirm(copy.deleteConfirm)) return;
    try {
      await deleteInventoryItem(item.id);
      onRefresh?.();
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.deleteFailed) });
    }
  };

  return (
    <Box>
      <Stack direction={{ xs: "column", md: "row" }} spacing={1.25} sx={{ mb: 1.5 }}>
        <TextField size="small" label={copy.search} value={query} onChange={(e) => setQuery(e.target.value)} sx={{ minWidth: 240, ...INV_INPUT_SX }} />
        <TextField select size="small" label={copy.vendor} value={vendorId} onChange={(e) => setVendorId(e.target.value)} sx={{ minWidth: 200 }}>
          <MenuItem value="all">{copy.allCategories}</MenuItem>
          {(vendors || []).map((vendor) => <MenuItem key={vendor.id} value={String(vendor.id)}>{vendor.name}</MenuItem>)}
        </TextField>
        <TextField select size="small" label={copy.status} value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} sx={{ minWidth: 160 }}>
          <MenuItem value="active">{copy.active}</MenuItem>
          <MenuItem value="inactive">{copy.inactive}</MenuItem>
          <MenuItem value="review">{copy.review}</MenuItem>
          <MenuItem value="all">{copy.allCategories}</MenuItem>
        </TextField>
        <Box sx={{ flex: 1 }} />
        <Button variant="contained" onClick={() => setEdit(blankForm())}>{copy.addItem}</Button>
      </Stack>
      <Tabs value={categoryId} onChange={(_, value) => setCategoryId(value)} variant="scrollable" scrollButtons="auto" sx={{ mb: 1 }}>
        <Tab value="all" label={copy.allCategories} />
        {(categories || []).filter((cat) => cat.is_active !== false && cat.is_active !== 0).map((cat) => (
          <Tab key={cat.id} value={String(cat.id)} label={cat.short_label || cat.name} />
        ))}
      </Tabs>
      <Box sx={{ overflowX: "auto" }}>
      <Table size="small" sx={{ minWidth: 980 }}>
        <TableHead>
          <TableRow>
            <TableCell>{copy.item}</TableCell>
            <TableCell>{copy.category}</TableCell>
            <TableCell>{copy.defaultVendor}</TableCell>
            <TableCell>{copy.purchaseUnit}</TableCell>
            <TableCell>{copy.stockUnit}</TableCell>
            <TableCell>{copy.currentStock}</TableCell>
            <TableCell>{copy.reorder}</TableCell>
            <TableCell>{copy.target}</TableCell>
            <TableCell>{copy.status}</TableCell>
            <TableCell />
          </TableRow>
        </TableHead>
        <TableBody>
          {visible.map((item) => (
            <TableRow key={item.id} hover sx={{ opacity: item.is_active === false ? 0.55 : 1 }}>
              <TableCell>
                <Typography fontWeight={650}>{item.name || item.item_name}</Typography>
                <Typography variant="caption" color="text.secondary">{item.sku}</Typography>
              </TableCell>
              <TableCell>{item.category_name}</TableCell>
              <TableCell>{item.vendor_name || item.proposed_vendor || "—"}</TableCell>
              <TableCell>{item.purchase_unit || item.unit}</TableCell>
              <TableCell>{item.stock_unit || item.unit}</TableCell>
              <TableCell>{stockText(item, copy)}</TableCell>
              <TableCell>{item.reorder_level ?? "—"}</TableCell>
              <TableCell>{item.target_stock ?? "—"}</TableCell>
              <TableCell><Chip size="small" label={item.stock_status === "NOT_COUNTED" ? copy.notCounted : item.stock_status === "OUT" ? copy.out : item.stock_status === "LOW" ? copy.low : (item.stock_status || (item.is_active === false ? copy.inactive : copy.ok))} /></TableCell>
              <TableCell>
                <Button size="small" onClick={() => setEdit({
                  ...item,
                  name: item.name || item.item_name,
                  category_id: String(item.category_id || ""),
                  default_vendor_id: item.default_vendor_id ? String(item.default_vendor_id) : "",
                  vendor_options: item.vendor_options || [],
                })}>{copy.edit}</Button>
                <Button size="small" onClick={() => deactivate(item)}>{item.is_active === false ? copy.reactivate : copy.deactivate}</Button>
                <Button size="small" color="error" onClick={() => remove(item)}>{copy.delete}</Button>
              </TableCell>
            </TableRow>
          ))}
          {visible.length === 0 ? (
            <TableRow><TableCell colSpan={10}><Typography color="text.secondary">{copy.noMatch}</Typography></TableCell></TableRow>
          ) : null}
        </TableBody>
      </Table>
      </Box>

      <Dialog open={Boolean(edit)} onClose={() => setEdit(null)} fullWidth maxWidth="md">
        <DialogTitle>{edit?.id ? copy.editItem : copy.addItem}</DialogTitle>
        <DialogContent>
          {edit ? (
            <Stack spacing={2} sx={{ pt: 1 }}>
              <Section title={copy.general}>
                <TextField label={copy.name} value={edit.name || ""} onChange={(e) => setEdit({ ...edit, name: e.target.value })} fullWidth sx={INV_INPUT_SX} />
                <TextField label="SKU" value={edit.sku || ""} onChange={(e) => setEdit({ ...edit, sku: e.target.value })} fullWidth sx={INV_INPUT_SX} />
                <TextField select label={copy.category} value={String(edit.category_id || "")} onChange={(e) => setEdit({ ...edit, category_id: e.target.value })} fullWidth>
                  {(categories || []).map((cat) => <MenuItem key={cat.id} value={String(cat.id)}>{cat.name}</MenuItem>)}
                </TextField>
                <TextField select label={copy.type} value={edit.inventory_type || "CONSUMABLE"} onChange={(e) => setEdit({ ...edit, inventory_type: e.target.value })} fullWidth>
                  <MenuItem value="CONSUMABLE">{copy.consumable}</MenuItem>
                  <MenuItem value="REUSABLE">{copy.reusable}</MenuItem>
                  <MenuItem value="DURABLE">{copy.durable}</MenuItem>
                </TextField>
              </Section>
              <Section title={copy.purchasing}>
                <Autocomplete
                  options={vendors || []}
                  getOptionLabel={(option) => option.name || ""}
                  value={(vendors || []).find((vendor) => String(vendor.id) === String(edit.default_vendor_id || "")) || null}
                  onChange={(_, vendor) => setEdit({ ...edit, default_vendor_id: vendor ? String(vendor.id) : "" })}
                  renderInput={(params) => <TextField {...params} label={copy.defaultVendor} />}
                />
                <TextField label={copy.purchaseUnit} value={edit.purchase_unit || ""} onChange={(e) => setEdit({ ...edit, purchase_unit: e.target.value })} fullWidth />
                <TextField label={copy.packSize} type="number" value={edit.pack_size ?? ""} onChange={(e) => setEdit({ ...edit, pack_size: e.target.value })} fullWidth helperText={copy.packHelp} />
                <TextField label={copy.lastCost} type="number" value={edit.default_unit_cost ?? ""} onChange={(e) => setEdit({ ...edit, default_unit_cost: e.target.value })} fullWidth />
                <VendorOptions edit={edit} setEdit={setEdit} vendors={vendors} copy={copy} />
              </Section>
              <Section title={copy.stock}>
                <TextField select label={copy.tracking} value={edit.tracking_mode || "QUANTITY"} onChange={(e) => setEdit({ ...edit, tracking_mode: e.target.value })} fullWidth>
                  <MenuItem value="QUANTITY">{copy.exactQty}</MenuItem>
                  <MenuItem value="STATUS">{copy.visualStatus}</MenuItem>
                </TextField>
                <TextField label={copy.stockUnit} value={edit.stock_unit || ""} onChange={(e) => setEdit({ ...edit, stock_unit: e.target.value })} fullWidth />
                <TextField label={copy.reorderLevel} type="number" value={edit.reorder_level ?? ""} onChange={(e) => setEdit({ ...edit, reorder_level: e.target.value })} fullWidth />
                <TextField label={copy.targetStock} type="number" value={edit.target_stock ?? ""} onChange={(e) => setEdit({ ...edit, target_stock: e.target.value })} fullWidth />
                {String(edit.tracking_mode) === "STATUS" ? (
                  <Stack direction="row" spacing={1}>
                    <TextField label={copy.buyWhenLow} type="number" value={edit.status_low_qty || ""} onChange={(e) => setEdit({ ...edit, status_low_qty: e.target.value })} fullWidth />
                    <TextField label={copy.buyWhenOut} type="number" value={edit.status_out_qty || ""} onChange={(e) => setEdit({ ...edit, status_out_qty: e.target.value })} fullWidth />
                  </Stack>
                ) : null}
              </Section>
              <Section title={copy.operations}>
                <FormControlLabel control={<Checkbox checked={edit.track_weekly_check !== false} onChange={(e) => setEdit({ ...edit, track_weekly_check: e.target.checked })} />} label={copy.includeFull} />
                <FormControlLabel control={<Checkbox checked={Boolean(edit.include_quick_check)} onChange={(e) => setEdit({ ...edit, include_quick_check: e.target.checked })} />} label={copy.includeQuick} />
                <FormControlLabel control={<Checkbox checked={edit.is_active !== false} onChange={(e) => setEdit({ ...edit, is_active: e.target.checked })} />} label={copy.active} />
              </Section>
              <Section title={copy.rinse}>
                <FormControlLabel control={<Checkbox checked={Boolean(edit.rinse_eligible)} onChange={(e) => setEdit({ ...edit, rinse_eligible: e.target.checked })} />} label={copy.rinseEligible} />
              </Section>
            </Stack>
          ) : null}
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={() => setEdit(null)}>{copy.cancel}</Button>
          <Button variant="contained" onClick={save}>{copy.save}</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}

function Section({ title, children }) {
  return (
    <Box>
      <Typography variant="subtitle2" fontWeight={700} sx={{ mb: 1 }}>{title}</Typography>
      <Stack spacing={1.25}>{children}</Stack>
    </Box>
  );
}

function VendorOptions({ edit, setEdit, vendors, copy }) {
  const options = edit.vendor_options || [];
  const add = () => setEdit({ ...edit, vendor_options: [...options, { vendor_id: "", purchase_unit: "", pack_size: "", unit_cost: "" }] });
  return (
    <Stack spacing={1}>
      <Typography variant="body2" color="text.secondary">{copy.altVendor}</Typography>
      {options.map((row, index) => (
        <Stack key={index} direction={{ xs: "column", sm: "row" }} spacing={1}>
          <Autocomplete
            sx={{ flex: 1 }}
            options={(vendors || []).filter((vendor) => String(vendor.id) !== String(edit.default_vendor_id || ""))}
            getOptionLabel={(option) => option.name || ""}
            value={(vendors || []).find((vendor) => String(vendor.id) === String(row.vendor_id || "")) || null}
            onChange={(_, vendor) => {
              const next = options.slice();
              next[index] = { ...row, vendor_id: vendor ? vendor.id : "" };
              setEdit({ ...edit, vendor_options: next });
            }}
            renderInput={(params) => <TextField {...params} label={copy.vendor} />}
          />
          <TextField label={copy.unit} value={row.purchase_unit || ""} onChange={(e) => {
            const next = options.slice();
            next[index] = { ...row, purchase_unit: e.target.value };
            setEdit({ ...edit, vendor_options: next });
          }} sx={{ width: { sm: 120 } }} />
          <TextField label={copy.pack} value={row.pack_size ?? ""} onChange={(e) => {
            const next = options.slice();
            next[index] = { ...row, pack_size: e.target.value };
            setEdit({ ...edit, vendor_options: next });
          }} sx={{ width: { sm: 100 } }} />
          <TextField label={copy.price} value={row.unit_cost ?? ""} onChange={(e) => {
            const next = options.slice();
            next[index] = { ...row, unit_cost: e.target.value };
            setEdit({ ...edit, vendor_options: next });
          }} sx={{ width: { sm: 110 } }} />
        </Stack>
      ))}
      <Button onClick={add}>{copy.addAlt}</Button>
    </Stack>
  );
}
