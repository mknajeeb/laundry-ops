import { useEffect, useState } from "react";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import {
  Accordion, AccordionDetails, AccordionSummary, Alert, Box, Button, Checkbox, Divider,
  FormControlLabel, Stack, TextField, Typography,
} from "@mui/material";
import { formatBusinessDateTime } from "../utils/rinseTimeFormat";
import {
  EQUIPMENT, PARTNER_MODULES, PARTNER_PHONE_NUMBERS, getExternalPartnerAccess,
  normalizePartnerConfig, partnerAuditSummary, partnerConfigError, partnerEffectiveStatus,
  getExternalPartnerHistory, putExternalPartnerAccess, setPartnerSelection, unavailablePartnerAccounts,
} from "./externalPartnerAccess";

const FIELDSET = { m: 0, p: 0, border: 0, minWidth: 0 };
const NATIVE_SELECT = { select: { native: true } };

function OptionSelect({ label, children, ...props }) {
  return (
    <TextField select size="small" label={label} slotProps={NATIVE_SELECT} {...props}>
      {children}
    </TextField>
  );
}

function AuditConfig({ title, config, accounts }) {
  const summary = partnerAuditSummary(config, accounts);
  return (
    <Box sx={{ flex: 1, minWidth: 0, overflowWrap: "anywhere" }}>
      <Typography variant="subtitle2">{title}</Typography>
      {summary ? (
        <Box component="ul" sx={{ my: 0.5, pl: 2.5, typography: "body2" }}>
          <li>Existing module accounts: {summary.accounts}</li>
          {summary.modules.map((module) => <li key={module}>{module}</li>)}
          <li>Equipment accounts: {summary.equipmentAccounts}</li>
          <li>Equipment scope: {summary.equipment}</li>
        </Box>
      ) : <Typography variant="body2">No saved configuration</Typography>}
    </Box>
  );
}

export function PartnerAccessHistory({ history, accounts }) {
  return (
    <Stack spacing={1}>
      <Typography component="h3" variant="subtitle1" fontWeight={700}>Change history</Typography>
      {!history.length && <Typography variant="body2" color="text.secondary">No changes recorded.</Typography>}
      {history.map((entry, index) => (
        <Box component="details" key={`${entry.changed_at}-${index}`} sx={{ p: 1, border: 1, borderColor: "divider", borderRadius: 1 }}>
          <Box component="summary" sx={{ cursor: "pointer", typography: "body2", overflowWrap: "anywhere" }}>
            {entry.actor_name || "Unknown administrator"} ·{" "}
            {formatBusinessDateTime(entry.changed_at, { withYear: true })}
          </Box>
          <Stack direction={{ xs: "column", sm: "row" }} spacing={2} sx={{ mt: 1 }}>
            <AuditConfig title="Previous" config={entry.previous} accounts={accounts} />
            <AuditConfig title="New" config={entry.current} accounts={accounts} />
          </Stack>
        </Box>
      ))}
    </Stack>
  );
}

export function PartnerAccessEditor({ snapshot, draft, setDraft, busy, conflict, onSave }) {
  const { accounts, company_modules: companyModules, effective_visibility: effectiveVisibility, history } = snapshot;
  const [effectiveAccountId, setEffectiveAccountId] = useState("");
  const effectiveAccount = accounts.find(({ id }) => String(id) === effectiveAccountId);
  const dirty = JSON.stringify(draft) !== JSON.stringify(normalizePartnerConfig(snapshot.config));
  const validation = partnerConfigError(draft, accounts);
  const unavailable = unavailablePartnerAccounts(draft, accounts);
  const named = draft.account_ids !== null;
  const equipmentOn = draft.modules[EQUIPMENT];
  const phoneNumbers = draft.equipment.phone_numbers;
  const phoneScopeEditable = equipmentOn && draft.equipment.customer_key === "rinse";

  function changeModule(key, value) {
    setDraft((current) => ({ ...current, modules: { ...current.modules, [key]: value } }));
  }

  function changeEquipment(patch) {
    setDraft((current) => ({ ...current, equipment: { ...current.equipment, ...patch } }));
  }

  return (
    <>
      <Stack component="form" onSubmit={(event) => {
        event.preventDefault();
        if (dirty && !validation && !busy && !conflict) onSave();
      }} spacing={2}>
        <Stack component="fieldset" disabled={busy || conflict} sx={FIELDSET} spacing={2}>
          <Stack spacing={0.75}>
            <Typography component="h3" variant="subtitle1" fontWeight={700}>Existing module accounts</Typography>
            <Typography variant="body2" color="text.secondary">
              Applies to Performance, Weekly Schedule, Task Review, and Inventory. Only active Rinse accounts already in the selected company can be named.
            </Typography>
            <OptionSelect label="Account access" value={named ? "named" : "inherit"} onChange={(event) => {
              const useNamed = event.target.value === "named";
              setDraft((current) => ({ ...current, account_ids: useNamed ? [] : null }));
            }}>
              <option value="inherit">Inherit existing account access</option>
              <option value="named">Only named accounts</option>
            </OptionSelect>
            {named && (
              <Box role="group" aria-label="Named Rinse accounts">
                {!accounts.length && (
                  <Typography variant="body2" color="text.secondary">No active Rinse accounts are available.</Typography>
                )}
                {accounts.map(({ id, name, username }) => (
                  <FormControlLabel
                    key={id}
                    sx={{ display: "flex", m: 0, overflowWrap: "anywhere" }}
                    control={<Checkbox checked={draft.account_ids.includes(id)} onChange={(event) => {
                      const { checked } = event.target;
                      setDraft((current) => ({
                        ...current, account_ids: setPartnerSelection(current.account_ids, id, checked),
                      }));
                    }} />}
                    label={name && name !== username ? `${name} (${username})` : username}
                  />
                ))}
              </Box>
            )}
            {unavailable.length > 0 && (
              <Alert severity="warning" action={
                <Button color="inherit" size="small" onClick={() => setDraft((current) => ({
                  ...current,
                  account_ids: current.account_ids?.filter((id) => !unavailable.includes(id)) ?? null,
                  equipment: { ...current.equipment, account_ids: current.equipment.account_ids.filter((id) => !unavailable.includes(id)) },
                }))}>Remove</Button>
              }>
                {unavailable.length} selected {unavailable.length === 1 ? "account is" : "accounts are"} no longer eligible.
              </Alert>
            )}
          </Stack>

          <Divider />
          <Stack spacing={1.5}>
            <Typography component="h3" variant="subtitle1" fontWeight={700}>Module permissions</Typography>
            <Typography variant="body2" color="text.secondary">
              Partner settings cannot turn on a company module. Inherit preserves existing restrictions.
              Saved access shows whether any eligible account can use a module. Draft access previews edits
              and is still subject to existing permissions and data restrictions.
            </Typography>
            {PARTNER_MODULES.map(([key, label]) => (
              <Stack key={key} direction={{ xs: "column", sm: "row" }} alignItems={{ sm: "center" }} spacing={1}>
                <OptionSelect
                  label={label}
                  value={draft.modules[key] === null ? "inherit" : draft.modules[key] ? "on" : "off"}
                  onChange={(event) => {
                    const { value } = event.target;
                    changeModule(key, value === "inherit" ? null : value === "on");
                  }}
                  sx={{ flex: 1 }}
                >
                  {key !== EQUIPMENT && <option value="inherit">Inherit existing restrictions</option>}
                  <option value="on">On</option>
                  <option value="off">Off</option>
                </OptionSelect>
                <Box sx={{ flex: 1 }}>
                  <Typography variant="body2">Company module: {companyModules?.[key] === true ? "On" : "Off"}</Typography>
                  {typeof effectiveVisibility?.[key] === "boolean" && (
                    <Typography variant="body2" color="text.secondary">
                      Saved access: {effectiveVisibility[key] ? "Available to eligible accounts" : "Unavailable"}
                    </Typography>
                  )}
                  {(dirty || typeof effectiveVisibility?.[key] !== "boolean") && (
                    <Typography variant="body2" color="text.secondary">
                      {dirty ? "Draft access" : "Effective"}: {partnerEffectiveStatus(draft, companyModules, key, accounts)}
                    </Typography>
                  )}
                </Box>
              </Stack>
            ))}
          </Stack>

          <Divider />
          <Stack spacing={1}>
            <Typography component="h3" variant="subtitle1" fontWeight={700}>Recording Equipment scope</Typography>
            <Typography variant="body2" color="text.secondary">
              When sharing is effective, the selected phones form a dedicated Rinse pool. Reserve them for
              Rinse work. Only new checkouts by explicitly Rinse Exclusive workers are tagged Rinse;
              earlier checkouts are not reclassified.
              History with an unknown or unassigned customer stays internal, even for selected phones.
            </Typography>
            <Typography variant="body2" color="text.secondary">
              Saving while Equipment is on grants a scoped read-only permission to the Equipment accounts
              selected here. The other Rinse modules and the staff equipment permissions are unchanged.
            </Typography>
            <Box role="group" aria-label="Recording Equipment accounts">
              <Typography variant="subtitle2">Recording Equipment accounts</Typography>
              {!accounts.length && <Typography variant="body2" color="text.secondary">No active Rinse accounts are available.</Typography>}
              {accounts.map(({ id, name, username }) => (
                <FormControlLabel
                  key={id}
                  sx={{ display: "flex", m: 0, overflowWrap: "anywhere" }}
                  control={<Checkbox checked={draft.equipment.account_ids.includes(id)} onChange={(event) => {
                    const { checked } = event.target;
                    setDraft((current) => ({
                      ...current,
                      equipment: { ...current.equipment, account_ids: setPartnerSelection(current.equipment.account_ids, id, checked) },
                    }));
                  }} />}
                  label={name && name !== username ? `${name} (${username})` : username}
                />
              ))}
            </Box>
            <OptionSelect
              label="Equipment customer"
              value={draft.equipment.customer_key ?? ""}
              disabled={!equipmentOn}
              onChange={(event) => changeEquipment({
                customer_key: event.target.value || null,
                ...(!event.target.value && { phone_numbers: [] }),
              })}
            >
              <option value="">No customer selected</option>
              <option value="rinse">Rinse</option>
            </OptionSelect>
            <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
              <Button size="small" type="button" disabled={!phoneScopeEditable || phoneNumbers.length === PARTNER_PHONE_NUMBERS.length}
                onClick={() => changeEquipment({ phone_numbers: [...PARTNER_PHONE_NUMBERS] })}>
                Select All
              </Button>
              <Button size="small" type="button" disabled={!phoneScopeEditable || !phoneNumbers.length}
                onClick={() => changeEquipment({ phone_numbers: [] })}>
                Clear selection
              </Button>
              <Typography variant="body2" color="text.secondary" aria-live="polite">
                {phoneNumbers.length} of {PARTNER_PHONE_NUMBERS.length} phones selected
              </Typography>
            </Stack>
            <Box role="group" aria-label="Dedicated pool phone numbers"
              sx={{ display: "grid", gridTemplateColumns: { xs: "repeat(4, minmax(0, 1fr))", sm: "repeat(5, minmax(0, 1fr))" } }}>
              {PARTNER_PHONE_NUMBERS.map((number) => (
                <FormControlLabel
                  key={number}
                  sx={{ m: 0 }}
                  control={<Checkbox
                    size="small"
                    disabled={!phoneScopeEditable}
                    checked={phoneNumbers.includes(number)}
                    slotProps={{ input: { "aria-label": `Phone ${number}` } }}
                    onChange={(event) => changeEquipment({
                      phone_numbers: setPartnerSelection(phoneNumbers, number, event.target.checked),
                    })}
                  />}
                  label={number}
                />
              ))}
            </Box>
          </Stack>
        </Stack>

        {validation && <Alert severity="warning">{validation}</Alert>}
        <Stack direction={{ xs: "column", sm: "row" }} alignItems={{ sm: "center" }} spacing={1}>
          <Button type="submit" variant="contained" disabled={busy || conflict || !dirty || Boolean(validation)}>
            {busy ? "Saving…" : "Save partner access"}
          </Button>
          {dirty && <Typography variant="body2" color="text.secondary">Unsaved changes</Typography>}
        </Stack>
      </Stack>
      <Divider />
      <Stack spacing={0.75}>
        <Typography component="h3" variant="subtitle1" fontWeight={700}>Saved access by account</Typography>
        <OptionSelect label="Review account" value={effectiveAccount ? effectiveAccountId : ""}
          onChange={(event) => setEffectiveAccountId(event.target.value)}>
          <option value="">Select a Rinse account</option>
          {accounts.map(({ id, name, username }) => (
            <option key={id} value={id}>{name && name !== username ? `${name} (${username})` : username}</option>
          ))}
        </OptionSelect>
        {effectiveAccount?.effective_modules && PARTNER_MODULES.map(([key, label]) => (
          <Typography key={key} variant="body2">
            {label}: {effectiveAccount.effective_modules[key] ? "Available" : "Unavailable"}
          </Typography>
        ))}
      </Stack>
      <Divider />
      <PartnerAccessHistory history={history} accounts={accounts} />
    </>
  );
}

function accessError(error, fallback) {
  const body = error?.response?.data;
  return typeof body?.message === "string" ? body.message : typeof body?.error === "string" ? body.error : fallback;
}

function PartnerAccessSettings() {
  const [request, setRequest] = useState({ selection: null });
  const [snapshot, setSnapshot] = useState(null);
  const [draft, setDraft] = useState(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [saveError, setSaveError] = useState("");
  const [conflict, setConflict] = useState(false);
  const [notice, setNotice] = useState("");
  const [historyBusy, setHistoryBusy] = useState(false);
  const [historyError, setHistoryError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    getExternalPartnerAccess(request.selection, controller.signal).then(({ data }) => {
      if (controller.signal.aborted) return;
      setSnapshot(data);
      setDraft(data?.config ? normalizePartnerConfig(data.config) : null);
      setLoading(false);
    }).catch((error) => {
      if (controller.signal.aborted) return;
      setLoadError(accessError(error, error?.response?.status === 403
        ? "You do not have permission to manage external partner access for this organization."
        : "Could not load external partner access."));
      setLoading(false);
    });
    return () => controller.abort();
  }, [request]);

  const selection = request.selection ?? (snapshot ? {
    company_id: snapshot.company_id,
    partner_key: snapshot.partner_key,
  } : null);

  function load(nextSelection) {
    setLoading(true);
    setDraft(null);
    setLoadError("");
    setSaveError("");
    setHistoryError("");
    setConflict(false);
    setRequest({ selection: nextSelection });
  }

  function changeScope(nextSelection) {
    if (draft && JSON.stringify(draft) !== JSON.stringify(normalizePartnerConfig(snapshot.config))
      && !window.confirm("Discard your unsaved partner access changes and switch scope?")) return;
    setNotice("");
    load(nextSelection);
  }

  async function save() {
    setSaving(true);
    setSaveError("");
    setHistoryError("");
    setNotice("");
    try {
      const { data } = await putExternalPartnerAccess(snapshot, draft);
      setNotice("External partner access saved.");
      if (data?.config && data.company_id === snapshot.company_id && data.partner_key === snapshot.partner_key) {
        setSnapshot(data);
        setDraft(normalizePartnerConfig(data.config));
      } else {
        load(selection);
      }
    } catch (error) {
      const stale = [409, 412].includes(error?.response?.status);
      setConflict(stale);
      setSaveError(stale
        ? "These settings changed since you loaded them. Review your unsaved edits, then reload the latest settings before trying again."
        : accessError(error, "Could not save external partner access."));
    } finally {
      setSaving(false);
    }
  }

  async function loadOlder() {
    setHistoryBusy(true);
    setHistoryError("");
    try {
      const { data } = await getExternalPartnerHistory(snapshot);
      setSnapshot((current) => current === snapshot ? {
        ...current,
        history: [...current.history, ...data.history],
        history_next_before: data.history_next_before,
      } : current);
    } catch (error) {
      setHistoryError(accessError(error, "Could not load older permission changes."));
    } finally {
      setHistoryBusy(false);
    }
  }

  return (
    <Stack spacing={2} aria-busy={loading || saving}>
      <Typography variant="body2" color="text.secondary">
        Manage the named partner accounts, module permissions and equipment pool for one company at a time.
      </Typography>
      {snapshot && selection && (
        <Stack direction={{ xs: "column", sm: "row" }} spacing={1}>
          <OptionSelect label="Company" value={selection.company_id ?? ""} fullWidth
            disabled={loading || saving || snapshot.companies.length < 2}
            onChange={(event) => changeScope({ ...selection, company_id: Number(event.target.value) })}>
            {!snapshot.companies.length && <option value="">No available companies</option>}
            {snapshot.companies.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}
          </OptionSelect>
          <OptionSelect label="External partner" value={selection.partner_key ?? ""} fullWidth
            disabled={loading || saving || snapshot.partners.length < 2}
            onChange={(event) => changeScope({ ...selection, partner_key: event.target.value })}>
            {!snapshot.partners.length && <option value="">No available partners</option>}
            {snapshot.partners.map(({ key, label }) => <option key={key} value={key}>{label}</option>)}
          </OptionSelect>
        </Stack>
      )}
      {notice && <Alert severity="success">{notice}</Alert>}
      {loading && <Typography role="status" variant="body2">Loading external partner access…</Typography>}
      {loadError && (
        <Alert severity="error" action={<Button color="inherit" onClick={() => load(selection)}>Retry</Button>}>
          {loadError}
        </Alert>
      )}
      {!loading && !loadError && snapshot?.available === false && (
        <Alert severity="warning" action={<Button color="inherit" onClick={() => load(selection)}>Retry</Button>}>
          Partner settings storage is unavailable. Access cannot be changed right now.
        </Alert>
      )}
      {saveError && (
        <Alert severity={conflict ? "warning" : "error"}>
          {saveError}
          {conflict && (
            <Box sx={{ mt: 0.5 }}>
              <Button size="small" color="inherit" onClick={() => load(selection)}>
                Discard edits and reload latest settings
              </Button>
            </Box>
          )}
        </Alert>
      )}
      {!loading && !loadError && !draft && (
        <Typography variant="body2" color="text.secondary">No partner configuration is available for this organization.</Typography>
      )}
      {!loading && draft && snapshot.available !== false && (
        <PartnerAccessEditor snapshot={snapshot} draft={draft} setDraft={setDraft} busy={saving} conflict={conflict} onSave={save} />
      )}
      {!loading && draft && snapshot.history_next_before != null && (
        <Box><Button size="small" disabled={saving || historyBusy} onClick={loadOlder}>
          {historyBusy ? "Loading…" : "Load older permission changes"}
        </Button></Box>
      )}
      {historyError && <Alert severity="error">{historyError}</Alert>}
    </Stack>
  );
}

export default function ExternalPartnerAccessPanel() {
  const [open, setOpen] = useState(false);
  const [opened, setOpened] = useState(false);
  return (
    <Accordion variant="outlined" disableGutters expanded={open} onChange={(_, expanded) => {
      setOpen(expanded);
      if (expanded) setOpened(true);
    }} sx={{ mb: 2 }}>
      <AccordionSummary id="external-partner-access-heading" aria-controls="external-partner-access-content" expandIcon={<ExpandMoreIcon />}>
        <Typography variant="subtitle1" fontWeight={700}>External Partner Access</Typography>
      </AccordionSummary>
      <AccordionDetails>
        {opened && <PartnerAccessSettings />}
      </AccordionDetails>
    </Accordion>
  );
}
