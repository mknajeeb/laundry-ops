// An explicit empty list means no new roles are configured. The catalog
// fallback is for older responses and local fixtures only.
export function plannerTimedRoleChoices(choices, catalog) {
  if (Array.isArray(choices)) return choices;
  return (catalog || []).filter((row) => row.active !== false && row.uses_time_slots !== false);
}

export function plannerConfiguredRoleLabel(choices, code) {
  const choice = choices?.find((option) => option.code === code);
  return choice?.label || choice?.name || "";
}

export function plannerRoleOptions(choices, { selected = "", labelForCode = (code) => code } = {}) {
  const options = choices.map(({ code, label, name }) => ({ code, label: label || labelForCode(code, name) }));
  // Keep the current value on the row being edited, not in other rows or
  // in the new-role picker.
  if (selected && !options.some(({ code }) => code === selected)) {
    options.unshift({ code: selected, label: labelForCode(selected), savedOnly: true });
  }
  return options;
}
