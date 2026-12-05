/** Summarize independent Basic Info requests. A failed section must not look like a full save. */

export function summarizeSettled(results) {
  const saved = [];
  const failed = [];
  for (const item of results || []) {
    if (item?.ok) saved.push(item.label);
    else {
      failed.push({
        label: item?.label || "Section",
        message: item?.message || "Save failed",
      });
    }
  }
  return { ok: failed.length === 0, saved, failed };
}

export function profileSaveFailureMessage({ saved, failed, noneLabel, template }) {
  const savedText = saved.length ? saved.join(", ") : noneLabel;
  const failedText = failed.map((item) => `${item.label}: ${item.message}`).join("; ");
  return String(template || "")
    .replace("{saved}", savedText)
    .replace("{failed}", failedText);
}
