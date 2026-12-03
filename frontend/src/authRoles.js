/** Permission codes only. A payroll classification label is not a permission. */

export function permissionRoleCodes(selected, choices) {
  const codes = new Set();
  const nameToCode = new Map();
  for (const role of choices || []) {
    const code = String(role?.code || "").trim().toUpperCase();
    if (!code) continue;
    codes.add(code);
    const name = String(role?.name || "").trim().toUpperCase();
    if (name && name !== code) nameToCode.set(name, code);
  }
  const out = [];
  const seen = new Set();
  for (const raw of selected || []) {
    const token = String(raw || "").trim().toUpperCase();
    if (!token || seen.has(token)) continue;
    const code = nameToCode.get(token) || token;
    if (nameToCode.has(token) || codes.has(token) || !codes.size) {
      if (seen.has(code)) continue;
      seen.add(code);
      out.push(code);
      continue;
    }
    if (token.includes(" ")) continue;
    seen.add(token);
    out.push(token);
  }
  return out;
}
