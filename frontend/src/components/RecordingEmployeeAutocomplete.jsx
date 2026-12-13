import { useEffect, useState } from "react";
import { Autocomplete, Chip, Stack, TextField } from "@mui/material";
import { searchRecordingEquipmentEmployees } from "../api";
import { useI18n } from "../i18n/I18nContext";
import RecordingAssignedEmployee from "./RecordingAssignedEmployee";

const employeeLabel = (employee) => employee.name || `#${employee.id}`;

export default function RecordingEmployeeAutocomplete({ value, onChange, disabled }) {
  const { t } = useI18n();
  const [search, setSearch] = useState(null);
  const [result, setResult] = useState(null);

  useEffect(() => {
    if (!search || disabled) return undefined;
    const request = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const { data } = await searchRecordingEquipmentEmployees(search.query, request.signal);
        if (!request.signal.aborted) setResult({ search, employees: (data.employees ?? []).slice(0, 50) });
      } catch {
        if (!request.signal.aborted) setResult({ search, failed: true });
      }
    }, 250);
    return () => {
      window.clearTimeout(timer);
      request.abort();
    };
  }, [search, disabled]);

  const current = result?.search === search ? result : null;
  const employees = current?.employees ?? [];
  // Keep the selected employee valid even if the directory omits them or
  // the current search doesn't match their name.
  const options = value && !employees.some((employee) => employee.id === value.id)
    ? [value, ...employees]
    : employees;
  const searchError = t("recordingEquipment.employeeSearchError");

  return (
    <Stack spacing={0.5} alignItems="flex-start">
      <Autocomplete
        fullWidth
        open={search != null && !disabled}
        onOpen={() => setSearch((old) => old ?? { query: "" })}
        onClose={() => setSearch(null)}
        onInputChange={(_event, input, reason) => {
          if (reason === "input" || reason === "clear") setSearch({ query: input.trim() });
        }}
        value={value}
        onChange={(_event, employee) => onChange(employee)}
        disabled={disabled}
        options={options}
        filterOptions={(entries) => entries}
        filterSelectedOptions
        getOptionLabel={employeeLabel}
        getOptionKey={(employee) => employee.id}
        isOptionEqualToValue={(employee, selected) => employee.id === selected.id}
        getOptionDisabled={(employee) => employee.active !== true}
        loading={search != null && !current}
        loadingText={t("recordingEquipment.loading")}
        noOptionsText={current?.failed ? searchError : t("recordingEquipment.noEmployees")}
        clearText={t("recordingEquipment.clearAssignedEmployee")}
        renderOption={({ key, ...props }, employee) => (
          <li key={key} {...props}><RecordingAssignedEmployee employee={employee} /></li>
        )}
        renderInput={(params) => (
          <TextField {...params} label={t("recordingEquipment.assignedEmployee")}
            slotProps={{ htmlInput: { ...params.inputProps, maxLength: 255 } }} />
        )}
      />
      {value?.active === false ? (
        <Chip size="small" variant="outlined" label={t("recordingEquipment.inactiveEmployee")} />
      ) : null}
    </Stack>
  );
}
