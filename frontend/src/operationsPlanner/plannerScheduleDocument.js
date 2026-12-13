/** Visual employee and team schedules. Hours come from the planner's shiftHours helper. */

import { scheduleRoleLabel } from "../components/weeklySchedule/weeklyScheduleRoles";
import { currentLocale } from "../i18n/I18nContext";
import { startsAtLabel } from "./plannerClipboard";
import { effectiveRoleRows, visibleBreaks } from "./plannerGeometry";
import { DAY_NAMES, DAY_ORDER, shiftHours } from "./plannerModel";
import { plannerConfiguredRoleLabel } from "./plannerRoleChoices";
import { visibleTaskTitle } from "./plannerTaskStatus";
import { addIsoDays, formatLongDate, weekDate } from "./plannerRecurrence";

function escapeXml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function hoursText(value) {
  const number = Math.round(Number(value || 0) * 100) / 100;
  if (!number) return "0";
  return Number.isInteger(number) ? String(number) : number.toFixed(2).replace(/0$/, "").replace(/\.$/, "");
}

function clock(value) {
  const text = String(value || "").slice(0, 5);
  if (!/^\d{2}:\d{2}$/.test(text)) return "";
  const hour = Number(text.slice(0, 2));
  const minute = text.slice(3);
  const suffix = hour >= 12 ? "PM" : "AM";
  const display = hour % 12 || 12;
  return minute === "00" ? `${display} ${suffix}` : `${display}:${minute} ${suffix}`;
}

function taskName(task) {
  return visibleTaskTitle(task, scheduleRoleLabel(task?.role));
}

function statusCaption(model) {
  if (model.status === "Unpublished changes") return model.status;
  if (model.status === "Published" && model.publishedRevision) return `Published revision ${model.publishedRevision}`;
  return `${model.status} schedule`;
}

function roleText(entry, roleChoices, locale) {
  const label = (role) => String(role || "").split(",").map((part) => {
    const code = part.trim();
    return plannerConfiguredRoleLabel(roleChoices, code) || scheduleRoleLabel(code) || code;
  }).filter(Boolean).join(", ");
  const roles = effectiveRoleRows(entry);
  if (!roles.length) return label(entry.role);
  return roles.map((role) => {
    const name = label(role.role);
    if (role.flexible_end && !role.end_time) return `${name} — ${startsAtLabel(role.start_time, locale)}`;
    return `${name} ${clock(role.start_time)}${role.end_time ? `–${clock(role.end_time)}` : ""}`;
  }).join("; ");
}

function breakText(entry) {
  return visibleBreaks(entry).map((slot) => slot.timed
    ? `${clock(slot.start_time)}–${clock(slot.end_time)}`
    : `${slot.minutes} min untimed`).join(", ");
}

export function employeeWeekModel({
  employeeName = "",
  orgName = "",
  weekStart = "",
  status = "draft",
  publishedRevision = null,
  entries = [],
  tasks = [],
  roleChoices,
  locale = currentLocale(),
  includeTasks = true,
  includeBreaks = true,
} = {}) {
  const days = DAY_ORDER.map((dow) => {
    const shifts = (entries || []).filter((entry) => Number(entry.day_of_week) === dow);
    const dayTasks = includeTasks
      ? (tasks || []).filter((task) => Number(task.day_of_week) === dow && !task.remove)
      : [];
    let gross = 0;
    let net = 0;
    let open = 0;
    shifts.forEach((shift) => {
      if (shift.flexible_end) {
        open += 1;
        return;
      }
      const hours = shiftHours(shift);
      gross += hours.gross;
      net += hours.net;
    });
    const hoursCaption = open && !gross
      ? "Hours not determined"
      : open
        ? `${hoursText(net)} net confirmed`
        : `${hoursText(net)} net / ${hoursText(gross)} gross`;
    return {
      dow,
      name: DAY_NAMES[dow],
      date: weekDate(weekStart, dow),
      off: shifts.length === 0 && dayTasks.length === 0,
      open,
      hoursCaption,
      shifts: shifts.map((shift) => {
        const openShift = Boolean(shift.flexible_end);
        const start = clock(shift.start_time);
        const end = openShift ? "" : clock(shift.end_time);
        return {
          start,
          end,
          when: openShift ? startsAtLabel(shift.start_time, locale) : `${start} – ${end}`,
          role: roleText(shift, roleChoices, locale),
          breaks: includeBreaks ? breakText(shift) : "",
        };
      }),
      tasks: dayTasks.map((task) => ({
        name: taskName(task),
        when: task.timing_mode === "specific_time" && task.start_time
          ? `${clock(task.start_time)}–${clock(task.end_time)}`
          : (Number(task.estimated_minutes) > 0 ? `${task.estimated_minutes} min` : "Anytime"),
      })),
      gross,
      net,
    };
  });
  const weekEnd = addIsoDays(weekStart, 6);
  return {
    employeeName,
    orgName,
    weekStart,
    weekEnd,
    weekLabel: weekStart ? `${formatLongDate(weekStart)} – ${formatLongDate(weekEnd)}` : "",
    status: status === "published" || status === "snapshot" ? "Published" : (status === "approved" ? "Approved" : (status === "unpublished" ? "Unpublished changes" : "Draft")),
    publishedRevision: status === "published" || status === "snapshot" ? (Number(publishedRevision) || null) : null,
    days,
    gross: days.reduce((sum, day) => sum + day.gross, 0),
    net: days.reduce((sum, day) => sum + day.net, 0),
    hoursCaption: days.some((day) => day.open)
      ? (days.some((day) => day.gross) ? `Week ${hoursText(days.reduce((sum, day) => sum + day.net, 0))} net confirmed · Start-only hours not determined` : "Hours not determined")
      : `Week ${hoursText(days.reduce((sum, day) => sum + day.net, 0))} net hours · ${hoursText(days.reduce((sum, day) => sum + day.gross, 0))} gross hours`,
  };
}

export function employeeWeekSvg(model) {
  const width = 1200;
  const height = 820;
  const columns = model.days.map((day, index) => {
    const x = 36 + index * 164;
    const lines = [];
    let y = 196;
    if (day.off) {
      lines.push(`<text x="${x + 74}" y="${y}" text-anchor="middle" font-size="15" fill="#667085">Day off</text>`);
    }
    day.shifts.forEach((shift) => {
      wrapText(shift.when || `${shift.start} – ${shift.end}`, 19).forEach((line) => {
        lines.push(`<text x="${x + 10}" y="${y}" font-size="14" font-weight="700" fill="#122033">${escapeXml(line)}</text>`);
        y += 18;
      });
      y += 4;
      if (shift.role) {
        shift.role.split("; ").flatMap((role) => wrapText(role, 21)).forEach((line) => {
          lines.push(`<text x="${x + 10}" y="${y}" font-size="12" fill="#175cd3">${escapeXml(line)}</text>`);
          y += 16;
        });
      }
      if (shift.breaks) {
        shift.breaks.split(", ").flatMap((slot) => wrapText(`Break ${slot}`, 21)).forEach((line) => {
          lines.push(`<text x="${x + 10}" y="${y}" font-size="12" fill="#b54708">${escapeXml(line)}</text>`);
          y += 16;
        });
      }
      y += 8;
    });
    day.tasks.forEach((task) => {
      wrapText(task.name, 21).forEach((line) => {
        lines.push(`<text x="${x + 10}" y="${y}" font-size="12" fill="#344054">${escapeXml(line)}</text>`);
        y += 16;
      });
      lines.push(`<text x="${x + 10}" y="${y}" font-size="11" fill="#667085">${escapeXml(task.when)}</text>`);
      y += 20;
    });
    const hours = wrapText(day.hoursCaption || `${hoursText(day.net)} net / ${hoursText(day.gross)} gross`, 21);
    const dateLabel = day.date ? day.date.slice(5).replace("-", "/") : "";
    return `<g>
      <clipPath id="day-clip-${index}"><rect x="${x + 6}" y="172" width="140" height="560"/></clipPath>
      <rect x="${x}" y="118" width="152" height="660" rx="12" fill="${day.off ? "#f8fafc" : "#ffffff"}" stroke="#d0d5dd"/>
      <text x="${x + 76}" y="146" text-anchor="middle" font-size="14" font-weight="700" fill="#122033">${escapeXml(day.name)}</text>
      <text x="${x + 76}" y="164" text-anchor="middle" font-size="12" fill="#667085">${escapeXml(dateLabel)}</text>
      <g clip-path="url(#day-clip-${index})">${lines.join("")}</g>
      ${hours.map((line, lineIndex) => `<text x="${x + 10}" y="${748 + lineIndex * 14}" font-size="12" fill="#344054">${escapeXml(line)}</text>`).join("")}
    </g>`;
  }).join("");
  return `<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">
  <rect width="${width}" height="${height}" fill="#f4f7fb"/>
  <rect width="${width}" height="96" fill="#0f2744"/>
  <text x="36" y="40" font-family="Georgia, serif" font-size="26" fill="#ffffff">${escapeXml(model.orgName || "Schedule")}</text>
  <text x="36" y="68" font-family="Georgia, serif" font-size="16" fill="#d5dde6">${escapeXml(model.employeeName)}</text>
  <text x="1164" y="40" text-anchor="end" font-family="Georgia, serif" font-size="14" fill="#ffffff">${escapeXml(model.weekLabel)}</text>
  <text x="1164" y="64" text-anchor="end" font-family="Georgia, serif" font-size="13" fill="#d5dde6">${escapeXml(statusCaption(model))}</text>
  ${columns}
  <text x="36" y="802" font-family="Georgia, serif" font-size="14" fill="#122033">${escapeXml(model.hoursCaption || `Week ${hoursText(model.net)} net hours · ${hoursText(model.gross)} gross hours`)}</text>
</svg>`;
}

function dayCards(model) {
  return model.days.map((day) => {
    const body = day.off
      ? `<p class="off">Day off</p>`
      : day.shifts.map((shift) => `
          <p class="when">${escapeXml(shift.when || `${shift.start} – ${shift.end}`)}</p>
          ${shift.role ? `<p class="role">${escapeXml(shift.role)}</p>` : ""}
          ${shift.breaks ? `<p class="break">Break ${escapeXml(shift.breaks)}</p>` : ""}
        `).join("")
        + day.tasks.map((task) => `<p class="task">${escapeXml(task.name)} <span>${escapeXml(task.when)}</span></p>`).join("");
    const dateLabel = day.date ? formatLongDate(day.date).replace(/, \d{4}$/, "") : "";
    return `<article class="${day.off ? "off-day" : ""}">
      <header><strong>${escapeXml(day.name)}</strong><span>${escapeXml(dateLabel)}</span></header>
      ${body}
      <footer>${escapeXml(day.open ? day.hoursCaption : `${hoursText(day.net)} net · ${hoursText(day.gross)} gross`)}</footer>
    </article>`;
  }).join("");
}

export function employeeWeekHtml(model) {
  return `<!DOCTYPE html><html><head><title>${escapeXml(model.employeeName)} schedule</title>
    <style>
      @page { size: letter; margin: 0.45in; }
      body { font-family: Georgia, "Times New Roman", serif; color: #122033; margin: 0; background: #fff; }
      header.banner { background: #0f2744; color: #fff; padding: 22px 28px; display: flex; justify-content: space-between; gap: 16px; }
      header.banner h1 { margin: 0; font-size: 26px; font-weight: 500; }
      header.banner p { margin: 6px 0 0; color: #d5dde6; }
      header.banner .meta { text-align: right; }
      .grid { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 8px; padding: 16px; }
      article { min-width: 0; overflow-wrap: anywhere; border: 1px solid #d0d5dd; border-radius: 10px; min-height: 280px; padding: 10px; display: flex; flex-direction: column; break-inside: avoid; }
      article.off-day { background: #f8fafc; }
      article header strong { display: block; }
      article header span, .off, .break, .task span, footer { color: #667085; font-size: 12px; }
      .when { margin: 10px 0 0; font-weight: 700; }
      .role { margin: 2px 0 0; color: #175cd3; }
      .break { margin: 2px 0 0; color: #b54708; }
      .task { margin: 8px 0 0; font-size: 13px; }
      article footer { margin-top: auto; padding-top: 8px; }
      .totals { padding: 0 16px 16px; }
      @media screen and (max-width: 700px) { .grid { grid-template-columns: repeat(auto-fit, minmax(min(140px, 100%), 1fr)); } }
      @media print { .grid { padding: 8px 0; } }
    </style></head><body>
    <header class="banner">
      <div><h1>${escapeXml(model.orgName || "Schedule")}</h1><p>${escapeXml(model.employeeName)}</p></div>
      <div class="meta"><p>${escapeXml(model.weekLabel)}</p><p>${escapeXml(statusCaption(model))}</p></div>
    </header>
    <section class="grid">${dayCards(model)}</section>
    <p class="totals">${escapeXml(model.hoursCaption || `Week ${hoursText(model.net)} net hours · ${hoursText(model.gross)} gross hours`)}</p>
    </body></html>`;
}

export function teamScheduleHtml({ orgName, weekStart, status, publishedRevision = null, employees, entries, tasks, roleChoices, locale, includeTasks = false, includeBreaks = true }) {
  const sections = (employees || []).map((employee) => employeeWeekModel({
    employeeName: employee.display_name,
    orgName,
    weekStart,
    status,
    publishedRevision,
    roleChoices,
    locale,
    entries: (entries || []).filter((entry) => Number(entry.user_id) === Number(employee.user_id)),
    tasks: (tasks || []).filter((task) => Number(task.user_id) === Number(employee.user_id)),
    includeTasks,
    includeBreaks,
  })).filter((model) => model.days.some((day) => day.shifts.length || day.tasks.length));
  const body = sections.map((model) => `<section class="person">${employeeWeekHtml(model).split("<body>")[1].split("</body>")[0]}</section>`).join("");
  return `<!DOCTYPE html><html><head><title>${escapeXml(orgName)} week schedule</title>
    <style>
      @page { size: letter; margin: 0.4in; }
      body { font-family: Georgia, serif; color: #122033; }
      .person { break-after: page; margin: 0 0 24px; }
      .grid { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 8px; padding: 12px 0; }
      article { min-width: 0; overflow-wrap: anywhere; border: 1px solid #d0d5dd; border-radius: 8px; padding: 8px; min-height: 180px; display: flex; flex-direction: column; break-inside: avoid; }
      article.off-day { background: #f8fafc; }
      header.banner { background: #0f2744; color: white; padding: 16px 20px; display: flex; justify-content: space-between; }
      header.banner h1 { margin: 0; font-size: 22px; font-weight: 500; }
      header.banner p { margin: 4px 0 0; }
      article header strong, article header span { display: block; }
      .when { margin: 8px 0 0; font-weight: 700; }
      .role { margin: 2px 0 0; color: #175cd3; }
      .break { margin: 2px 0 0; color: #b54708; font-size: 12px; }
      .task { margin: 8px 0 0; font-size: 13px; }
      .off, article footer, .totals { color: #667085; font-size: 12px; }
      article footer { margin-top: auto; }
      @media screen and (max-width: 700px) { .grid { grid-template-columns: repeat(auto-fit, minmax(min(140px, 100%), 1fr)); } }
    </style></head><body>${body}</body></html>`;
}

function pdfEscape(value) {
  return String(value ?? "")
    .replace(/[–—]/g, "-")
    .replace(/[^\x20-\x7E]/g, "")
    .replace(/\\/g, "\\\\")
    .replace(/\(/g, "\\(")
    .replace(/\)/g, "\\)");
}

function wrapText(value, width) {
  const lines = [];
  let current = "";
  for (const word of String(value || "").split(/\s+/).filter(Boolean)) {
    if (current && current.length + word.length + 1 > width) {
      lines.push(current);
      current = "";
    }
    if (!current && word.length > width) {
      const parts = word.match(new RegExp(`.{1,${width}}`, "g"));
      current = parts.pop();
      lines.push(...parts);
    } else {
      current = current ? `${current} ${word}` : word;
    }
  }
  return current ? [...lines, current] : lines;
}

/** Letter-size schedule card with one column per day. */
export function employeeWeekPdf(model) {
  const pageWidth = 792;
  const pageHeight = 612;
  const commands = [
    "0.06 0.15 0.27 rg",
    "0 540 792 72 re f",
    "BT /F1 16 Tf 1 1 1 rg 28 584 Td",
    `(${pdfEscape(model.orgName || "Schedule")}) Tj`,
    "0 -16 Td /F1 11 Tf",
    `(${pdfEscape(model.employeeName)}) Tj`,
    "0 -14 Td /F1 9 Tf",
    `(${pdfEscape(model.weekLabel)}) Tj ET`,
    "BT /F1 10 Tf 1 1 1 rg 620 572 Td",
    `(${pdfEscape(model.status)} schedule) Tj ET`,
  ];
  model.days.forEach((day, index) => {
    const x = 24 + index * 108;
    commands.push("0.82 0.84 0.87 RG", `${x} 32 100 486 re S`);
    commands.push(`BT /F1 10 Tf 0.07 0.13 0.2 rg ${x + 8} 500 Td (${pdfEscape(day.name.slice(0, 3))}) Tj ET`);
    let y = 482;
    const bits = day.off ? ["Day off"] : day.shifts.flatMap((shift) => [(shift.when || `${shift.start}-${shift.end}`).trim(), shift.role, shift.breaks ? `Break ${shift.breaks}` : ""].filter(Boolean));
    day.tasks.forEach((task) => bits.push(task.name, task.when));
    const wrapped = bits.flatMap((line) => wrapText(line, 20));
    wrapped.slice(0, 28).forEach((line) => {
      if (y < 78) return;
      commands.push(`BT /F1 8 Tf 0.07 0.13 0.2 rg ${x + 6} ${y} Td (${pdfEscape(line)}) Tj ET`);
      y -= 12;
    });
    const hours = wrapText(day.hoursCaption || `${hoursText(day.net)} net / ${hoursText(day.gross)} gross`, 23);
    hours.forEach((line, lineIndex) => {
      commands.push(`BT /F1 7 Tf 0.2 0.25 0.33 rg ${x + 6} ${56 - lineIndex * 10} Td (${pdfEscape(line)}) Tj ET`);
    });
  });
  const weekHours = model.days.some((day) => day.open)
    ? model.hoursCaption
    : `Week ${hoursText(model.net)} net hours, ${hoursText(model.gross)} gross hours`;
  commands.push(`BT /F1 11 Tf 0.07 0.13 0.2 rg 24 28 Td (${pdfEscape(weekHours)}) Tj ET`);
  const stream = commands.join("\n");
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
    `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${pageWidth} ${pageHeight}] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>`,
    `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`,
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
  ];
  let body = "%PDF-1.4\n";
  const offsets = [0];
  objects.forEach((object, index) => {
    offsets.push(body.length);
    body += `${index + 1} 0 obj\n${object}\nendobj\n`;
  });
  const xref = body.length;
  body += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  offsets.slice(1).forEach((offset) => {
    body += `${String(offset).padStart(10, "0")} 00000 n \n`;
  });
  body += `trailer << /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF`;
  return body;
}
