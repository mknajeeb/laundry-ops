import { useCallback, useEffect, useState } from "react";
import { Autocomplete, Button, Stack, TextField, ToggleButton, ToggleButtonGroup, Typography } from "@mui/material";
import { getInventoryShoppingList, saveInventoryShoppingQty } from "../../api";
import { LoadingBlock, SectionCard } from "./InventoryShared";
import { fill, invCopy, shownError } from "./inventoryCopy";

export default function ShoppingListPanel({ vendors, locale, refreshKey, onMessage }) {
  const copy = invCopy(locale);
  const [data, setData] = useState(null);
  const [group, setGroup] = useState("vendor");
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    try {
      setLoading(true);
      const res = await getInventoryShoppingList();
      setData(res?.data || null);
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.listFailed) });
    } finally {
      setLoading(false);
    }
  }, [onMessage]);

  useEffect(() => { load(); }, [load, refreshKey]);

  const groups = group === "category" ? data?.by_category || [] : data?.by_vendor || [];
  const text = (data?.text) || groups.map((bucket) => `${bucket.label}\n${(bucket.items || []).map((item) => `- ${item.name}: ${item.suggested_qty ?? "needs setup"} ${item.purchase_unit || ""}`).join("\n")}`).join("\n\n");

  const share = async () => {
    if (navigator.share) {
      try { await navigator.share({ title: copy.shopping, text }); return; } catch { /* fall through to copy */ }
    }
    try {
      await navigator.clipboard.writeText(text);
      onMessage?.({ type: "success", text: copy.copied });
    } catch {
      onMessage?.({ type: "error", text: copy.copyFailed });
    }
  };

  if (loading && !data) return <LoadingBlock />;

  return (
    <SectionCard
      title={copy.shopping}
      subtitle={copy.shoppingNote}
      action={
        <Stack direction="row" spacing={1}>
          <Button onClick={share}>{copy.copy}</Button>
          <Button variant="outlined" onClick={share}>{copy.share}</Button>
        </Stack>
      }
    >
      <ToggleButtonGroup exclusive size="small" value={group} onChange={(_, value) => value && setGroup(value)} sx={{ mb: 2 }}>
        <ToggleButton value="vendor">{copy.byVendor}</ToggleButton>
        <ToggleButton value="category">{copy.byCategory}</ToggleButton>
      </ToggleButtonGroup>
      {groups.length === 0 ? <Typography color="text.secondary">{copy.nothingToOrder}</Typography> : null}
      {groups.map((bucket) => (
        <Stack key={bucket.label} spacing={1} sx={{ mb: 2 }}>
          <Typography fontWeight={750}>{bucket.label}</Typography>
          {(bucket.items || []).map((item) => (
            <Stack key={item.id} direction={{ xs: "column", sm: "row" }} spacing={1} alignItems={{ sm: "center" }}>
              <Typography sx={{ flex: 1 }}>{item.name}: {item.suggested_qty ?? "Set target or pack size"} {item.purchase_unit || ""}</Typography>
              <Typography variant="body2" color="text.secondary">{fill(copy.onHandIncoming, { qty: item.current_stock ?? "—", incoming: item.incoming_stock || 0 })}</Typography>
              <TextField
                size="small"
                label={copy.orderQty}
                type="number"
                defaultValue={item.suggested_qty ?? ""}
                sx={{ width: 120 }}
                onBlur={async (e) => {
                  try {
                    await saveInventoryShoppingQty({ item_id: item.id, purchase_qty: e.target.value === "" ? null : Number(e.target.value) });
                  } catch (err) {
                    onMessage?.({ type: "error", text: shownError(locale, err, copy.qtyFailed) });
                  }
                }}
              />
              <Autocomplete
                sx={{ width: { xs: "100%", sm: 220 } }}
                options={vendors || []}
                getOptionLabel={(option) => option.name || ""}
                value={(vendors || []).find((vendor) => String(vendor.id) === String(item.vendor_id || "")) || null}
                onChange={async (_, vendor) => {
                  try {
                    await saveInventoryShoppingQty({ item_id: item.id, purchase_qty: item.suggested_qty, vendor_id: vendor?.id || null });
                    await load();
                  } catch (err) {
                    onMessage?.({ type: "error", text: shownError(locale, err, copy.vendorFailed) });
                  }
                }}
                renderInput={(params) => <TextField {...params} label={copy.buyFrom} size="small" />}
              />
            </Stack>
          ))}
        </Stack>
      ))}
    </SectionCard>
  );
}
