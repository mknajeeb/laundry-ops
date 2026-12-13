import { useCallback, useEffect, useState } from "react";
import { Button, Chip, Stack, Table, TableBody, TableCell, TableHead, TableRow, Typography } from "@mui/material";
import { migrateInventoryCatalog, previewInventoryCatalog } from "../../api";
import { LoadingBlock, SectionCard } from "./InventoryShared";
import { useI18n } from "../../i18n/I18nContext";
import { catalogActionLabel, invCopy, shownError } from "./inventoryCopy";

export default function CatalogReview({ onMessage }) {
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const [plan, setPlan] = useState(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    try {
      setLoading(true);
      const res = await previewInventoryCatalog();
      setPlan(res?.data || null);
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.catalogLoadFailed) });
    } finally {
      setLoading(false);
    }
  }, [onMessage]);

  useEffect(() => { load(); }, [load]);

  const apply = async () => {
    if (!window.confirm(copy.catalogConfirm)) return;
    try {
      const res = await migrateInventoryCatalog();
      onMessage?.({ type: "success", text: copy.catalogApplied });
      setPlan(res?.data || plan);
      await load();
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.catalogFailed) });
    }
  };

  if (loading && !plan) return <LoadingBlock />;
  const rows = [...(plan?.rows || []), ...(plan?.add || [])];
  return (
    <SectionCard
      title={copy.catalog}
      subtitle={copy.catalogNote}
      action={<Button variant="contained" onClick={apply}>{copy.applyCatalog}</Button>}
    >
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>{copy.existing}</TableCell>
            <TableCell>{copy.proposed}</TableCell>
            <TableCell>{copy.category}</TableCell>
            <TableCell>{copy.vendor}</TableCell>
            <TableCell>{copy.unit}</TableCell>
            <TableCell>{copy.balance}</TableCell>
            <TableCell>{copy.action}</TableCell>
            <TableCell>{copy.confirmation}</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {rows.map((row, index) => (
            <TableRow key={`${row.sku || row.existing || "row"}-${index}`}>
              <TableCell>{row.existing || "—"}</TableCell>
              <TableCell>{row.proposed || "—"}</TableCell>
              <TableCell>{row.category || "—"}</TableCell>
              <TableCell>{row.default_vendor || row.proposed_vendor || "—"}</TableCell>
              <TableCell>{row.purchase_unit || "—"}{row.pack_size ? ` / ${row.pack_size}` : ""}</TableCell>
              <TableCell>{row.balance ?? "—"}</TableCell>
              <TableCell><Chip size="small" label={catalogActionLabel(locale, row.action)} /></TableCell>
              <TableCell>{row.confirmation || copy.confirmedStay}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {rows.length === 0 ? <Typography color="text.secondary">{copy.noCatalogDiff}</Typography> : null}
    </SectionCard>
  );
}
