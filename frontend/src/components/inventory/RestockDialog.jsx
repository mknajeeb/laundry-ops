import { useEffect, useRef, useState } from "react";
import {
  Autocomplete,
  Button,
  Checkbox,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  MenuItem,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import { getInventoryCompanies, recordInventoryPurchase, uploadInventoryInvoiceFile } from "../../api";
import { businessTodayYmd } from "../../utils/businessTime";
import { useI18n } from "../../i18n/I18nContext";
import { invCopy, shownError } from "./inventoryCopy";

const emptyLine = () => ({ item_id: "", qty: "1", unit_cost: "", zero_cost_confirmed: false, zero_cost_reason: "", rinse_eligible: false, split: false, homeQty: "", otherQty: "", otherOrg: "" });

export default function RestockDialog({ open, onClose, vendors, items, onSaved }) {
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const keyRef = useRef("");
  const [vendorId, setVendorId] = useState("");
  const [invoiceNumber, setInvoiceNumber] = useState("");
  const [invoiceDate, setInvoiceDate] = useState(businessTodayYmd());
  const [tax, setTax] = useState("");
  const [shipping, setShipping] = useState("");
  const [discount, setDiscount] = useState("");
  const [receiveNow, setReceiveNow] = useState(true);
  const [lines, setLines] = useState([emptyLine()]);
  const [file, setFile] = useState(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [companies, setCompanies] = useState([]);
  const [homeOrg, setHomeOrg] = useState(null);

  useEffect(() => {
    if (!open) return;
    keyRef.current = crypto.randomUUID();
    setInvoiceDate(businessTodayYmd());
    setError("");
    getInventoryCompanies().then((res) => {
      setCompanies(res?.data?.companies || []);
      setHomeOrg(res?.data?.current_organization_id || null);
    }).catch(() => setCompanies([]));
  }, [open]);

  const save = async () => {
    setSaving(true);
    setError("");
    if (!vendorId) {
      setError(copy.errVendorRequired);
      setSaving(false);
      return;
    }
    const priced = lines.filter((line) => line.item_id);
    for (const line of priced) {
      const missing = line.unit_cost === "" || line.unit_cost == null;
      const cost = Number(line.unit_cost);
      if (missing || !Number.isFinite(cost) || cost < 0) {
        setError(copy.errCostRequired);
        setSaving(false);
        return;
      }
      if (cost === 0) {
        if (!line.zero_cost_confirmed) {
          setError(copy.errZeroConfirm);
          setSaving(false);
          return;
        }
        if (String(line.zero_cost_reason || "").trim().length < 3) {
          setError(copy.errZeroReason);
          setSaving(false);
          return;
        }
      }
    }
    try {
      const mismatch = lines.some((line) => {
        if (!line.split || !line.item_id) return false;
        return Number(line.homeQty || 0) + Number(line.otherQty || 0) !== Number(line.qty || 0);
      });
      if (mismatch) {
        setError(copy.allocationMismatch);
        setSaving(false);
        return;
      }
      const res = await recordInventoryPurchase({
        idempotency_key: keyRef.current,
        vendor_id: vendorId || null,
        vendor_invoice_number: invoiceNumber,
        invoice_date: invoiceDate,
        order_date: invoiceDate,
        tax: Number(tax || 0),
        shipping_charge: Number(shipping || 0),
        discount: Number(discount || 0),
        receive_now: receiveNow,
        lines: lines.filter((line) => line.item_id).map((line) => {
          const homeQty = Number(line.homeQty || 0);
          const otherQty = Number(line.otherQty || 0);
          const split = line.split && homeOrg && line.otherOrg;
          return {
            item_id: Number(line.item_id),
            qty_ordered: split ? homeQty + otherQty : Number(line.qty || 0),
            unit_cost: Number(line.unit_cost),
            zero_cost_confirmed: Boolean(line.zero_cost_confirmed),
            zero_cost_reason: line.zero_cost_reason || "",
            rinse_eligible: line.rinse_eligible,
            allocations: split ? [
              { organization_id: homeOrg, qty: homeQty },
              { organization_id: Number(line.otherOrg), qty: otherQty },
            ] : undefined,
          };
        }),
      });
      const id = res?.data?.id;
      if (id && file) await uploadInventoryInvoiceFile(id, file, false);
      onSaved?.(res?.data);
      onClose?.();
    } catch (e) {
      setError(shownError(locale, e, copy.purchaseFailed));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="md">
      <DialogTitle>{copy.restockTitle}</DialogTitle>
      <DialogContent>
        <Stack spacing={1.5} sx={{ pt: 1 }}>
          {error ? <TextField value={error} error fullWidth InputProps={{ readOnly: true }} /> : null}
          <Autocomplete
            options={vendors || []}
            getOptionLabel={(option) => option.name || ""}
            value={(vendors || []).find((vendor) => String(vendor.id) === String(vendorId)) || null}
            onChange={(_, vendor) => setVendorId(vendor ? String(vendor.id) : "")}
            renderInput={(params) => <TextField {...params} label={copy.vendorInvoice} helperText={copy.vendorInvoiceHelp} />}
          />
          <Stack direction={{ xs: "column", sm: "row" }} spacing={1.5}>
            <TextField label={copy.vendorInvoiceNumber} value={invoiceNumber} onChange={(e) => setInvoiceNumber(e.target.value)} fullWidth />
            <TextField label={copy.invoiceDate} type="date" value={invoiceDate} onChange={(e) => setInvoiceDate(e.target.value)} InputLabelProps={{ shrink: true }} fullWidth />
          </Stack>
          {lines.map((line, index) => (
            <Stack key={index} spacing={1} sx={{ p: 1.25, border: "1px solid", borderColor: "divider", borderRadius: 1.5 }}>
              <Stack direction={{ xs: "column", sm: "row" }} spacing={1}>
                <Autocomplete
                  sx={{ flex: 1 }}
                  options={(items || []).filter((item) => item.is_active !== false)}
                  getOptionLabel={(option) => option.name || option.item_name || ""}
                  value={(items || []).find((item) => String(item.id) === String(line.item_id)) || null}
                  onChange={(_, item) => setLines((prev) => prev.map((row, i) => i === index ? { ...row, item_id: item ? String(item.id) : "" } : row))}
                  renderInput={(params) => <TextField {...params} label={copy.item} />}
                />
                <TextField label={copy.qty} type="number" value={line.qty} onChange={(e) => setLines((prev) => prev.map((row, i) => i === index ? { ...row, qty: e.target.value } : row))} sx={{ width: { sm: 120 } }} />
                <TextField label={copy.unit} value={(items || []).find((item) => String(item.id) === String(line.item_id))?.purchase_unit || ""} InputProps={{ readOnly: true }} sx={{ width: { sm: 120 } }} />
                <TextField label={copy.unitPrice} type="number" value={line.unit_cost} onChange={(e) => setLines((prev) => prev.map((row, i) => i === index ? { ...row, unit_cost: e.target.value } : row))} sx={{ width: { sm: 140 } }} />
              </Stack>
              {line.unit_cost !== "" && Number(line.unit_cost) === 0 ? (
                <Stack direction={{ xs: "column", sm: "row" }} spacing={1}>
                  <FormControlLabel control={<Checkbox checked={Boolean(line.zero_cost_confirmed)} onChange={(e) => setLines((prev) => prev.map((row, i) => i === index ? { ...row, zero_cost_confirmed: e.target.checked } : row))} />} label={copy.zeroCostConfirm} />
                  <TextField label={copy.zeroCostReason} value={line.zero_cost_reason || ""} onChange={(e) => setLines((prev) => prev.map((row, i) => i === index ? { ...row, zero_cost_reason: e.target.value } : row))} fullWidth />
                </Stack>
              ) : null}
              <Stack direction="row" spacing={2} sx={{ flexWrap: "wrap" }}>
                <Typography variant="caption">{copy.receivedQty}: {receiveNow ? line.qty || 0 : 0}</Typography>
                <Typography variant="caption">{copy.remaining}: {line.split ? (Number(line.qty || 0) - Number(line.homeQty || 0) - Number(line.otherQty || 0)) : (receiveNow ? 0 : (line.qty || 0))}</Typography>
                <Typography variant="caption">{copy.invoiceAssociation}: {invoiceNumber || "—"}</Typography>
              </Stack>
              <FormControlLabel control={<Checkbox checked={line.split} onChange={(e) => setLines((prev) => prev.map((row, i) => i === index ? { ...row, split: e.target.checked } : row))} />} label={copy.splitLine} />
              {line.split ? (
                <Stack direction={{ xs: "column", sm: "row" }} spacing={1}>
                  <TextField label={copy.thisCompany} type="number" value={line.homeQty} onChange={(e) => setLines((prev) => prev.map((row, i) => i === index ? { ...row, homeQty: e.target.value } : row))} fullWidth />
                  <TextField select label={copy.otherCompany} value={line.otherOrg} onChange={(e) => setLines((prev) => prev.map((row, i) => i === index ? { ...row, otherOrg: e.target.value } : row))} fullWidth>
                    {(companies || []).filter((company) => Number(company.id) !== Number(homeOrg)).map((company) => (
                      <MenuItem key={company.id} value={String(company.id)}>{company.name}</MenuItem>
                    ))}
                  </TextField>
                  <TextField label={copy.otherQty} type="number" value={line.otherQty} onChange={(e) => setLines((prev) => prev.map((row, i) => i === index ? { ...row, otherQty: e.target.value } : row))} fullWidth />
                </Stack>
              ) : null}
            </Stack>
          ))}
          <Button onClick={() => setLines((prev) => [...prev, emptyLine()])}>{copy.addLine}</Button>
          <Stack direction={{ xs: "column", sm: "row" }} spacing={1.5}>
            <TextField label={copy.salesTax} type="number" value={tax} onChange={(e) => setTax(e.target.value)} fullWidth />
            <TextField label={copy.shipping} type="number" value={shipping} onChange={(e) => setShipping(e.target.value)} fullWidth />
            <TextField label={copy.discount} type="number" value={discount} onChange={(e) => setDiscount(e.target.value)} fullWidth />
          </Stack>
          <FormControlLabel control={<Checkbox checked={receiveNow} onChange={(e) => setReceiveNow(e.target.checked)} />} label={copy.receivedNow} />
          <Button component="label" variant="outlined">
            {file ? file.name : copy.attachInvoice}
            <input hidden type="file" accept="application/pdf,image/*" onChange={(e) => setFile(e.target.files?.[0] || null)} />
          </Button>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>{copy.cancel}</Button>
        <Button variant="contained" disabled={saving} onClick={save}>{receiveNow ? copy.saveRestock : copy.savePo}</Button>
      </DialogActions>
    </Dialog>
  );
}
