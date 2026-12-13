export function movedSchedulingRoleCodes(roles, shown, index, offset) {
  const first = roles.indexOf(shown[index]);
  const second = roles.indexOf(shown[index + offset]);
  if (first < 0 || second < 0) return null;
  const codes = roles.map(({ code }) => code);
  [codes[first], codes[second]] = [codes[second], codes[first]];
  return codes;
}

export function schedulingRoleChanges(draft, original) {
  const values = {
    name: draft.name.trim(),
    short_code: draft.short_code.trim().toUpperCase(),
    color: draft.color,
  };
  if (draft.display_order !== "") values.display_order = Number(draft.display_order);
  if (!original) return values;
  return Object.fromEntries(Object.entries(values).filter(([field, value]) => value !== original[field]));
}
