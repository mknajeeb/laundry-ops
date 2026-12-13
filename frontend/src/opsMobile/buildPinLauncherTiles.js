/**
 * Build PIN Menu launcher tiles from hub features + attendance snapshot.
 * Presentation only — does not invent permissions or punch rules.
 *
 * Take a Break / Resume Work are attendance tiles driven by hub snapshot
 * (clocked in / on break). Change Role is hidden while on break.
 *
 * Hang Dry is not a separate hub tile — it lives inside Revenue / Cash.
 * Clock is always last so operational tiles stay compact/mobile-first.
 */

export const PIN_LAUNCHER_META = {
  clock: {
    color: "#2d3d9c",
    iconKey: "clock",
  },
  switch_role: {
    label: "Role",
    color: "#4338ca",
    iconKey: "role",
  },
  take_break: {
    label: "Take a Break",
    color: "#0f766e",
    iconKey: "break",
  },
  resume_work: {
    label: "Resume Work",
    color: "#4338ca",
    iconKey: "role",
  },
  revenue_cost: {
    label: "Revenue / Cash",
    color: "#b45309",
    iconKey: "revenue",
  },
  checklist: {
    label: "End-of-Day Checklist",
    color: "#0f766e",
    iconKey: "tasks",
  },
  inventory: {
    label: "Inventory",
    color: "#0e7490",
    iconKey: "stock",
  },
  checkout: {
    label: "Checkout",
    color: "#1d4ed8",
    iconKey: "tasks",
  },
  rush_checkout: {
    label: "Rush Checkout",
    color: "#b91c1c",
    iconKey: "tasks",
  },
  team_status: {
    label: "Team Status",
    color: "#1d4ed8",
    iconKey: "team",
  },
  issues: {
    label: "Issues",
    color: "#9f1239",
    iconKey: "issue",
  },
  ops_dashboard: {
    label: "Dashboard",
    color: "#0f2744",
    iconKey: "dashboard",
  },
  scan_chronology: {
    label: "Scan Chronology",
    color: "#1d4ed8",
    iconKey: "scan",
  },
  payroll: {
    label: "Payroll",
    color: "#0f766e",
    iconKey: "payroll",
  },
  machines: {
    label: "Machines",
    color: "#0f2744",
    iconKey: "machines",
  },
  recording_equipment: {
    label: "Recording Equipment",
    color: "#0e7490",
    iconKey: "recording_equipment",
  },
  my_schedule: {
    label: "My Schedule",
    color: "#0f2744",
    iconKey: "tasks",
  },
  my_hours: {
    label: "My Worked Hours",
    color: "#0f2744",
    iconKey: "clock",
  },
  my_paystubs: {
    label: "My Paystubs",
    color: "#0f2744",
    iconKey: "tasks",
  },
  cleaning_tasks: {
    label: "Tasks",
    color: "#047857",
    iconKey: "tasks",
  },
  cleaning_task_review: {
    label: "Task Review",
    color: "#a16207",
    iconKey: "tasks",
  },
};

export const PIN_TILE_GROUP = {
  ops_dashboard: "management",
  issues: "management",
  scan_chronology: "management",
  payroll: "management",
  machines: "management",
  cleaning_task_review: "management",
  switch_role: "attendance",
  take_break: "attendance",
  resume_work: "attendance",
  clock: "attendance",
};

export function pinTileGroup(id, features) {
  if (id === "lost_found_report") {
    return features?.issues?.allowed ? "management" : "work";
  }
  return PIN_TILE_GROUP[id] || "work";
}

/** Preferred PIN Home order; Clock is appended last by buildPinLauncherTiles. */
export const PIN_HOME_FEATURE_ORDER = [
  "resume_work",
  "switch_role",
  "take_break",
  "cleaning_tasks",
  "cleaning_task_review",
  "team_status",
  "ops_dashboard",
  "issues",
  "scan_chronology",
  "payroll",
  "machines",
  "revenue_cost",
  "checklist",
  "inventory",
  "checkout",
  "rush_checkout",
  "recording_equipment",
  "my_schedule",
  "my_hours",
  "my_paystubs",
];

export const CLOCK_DISABLED_HELPER = "Use the shared attendance tablet.";

export const ROLE_CLOCK_IN_FIRST_MESSAGE =
  "Clock in first using the shared attendance tablet, then return here to change your role.";

export const ROLE_ON_BREAK_MESSAGE =
  "Finish your break before changing role. Use Resume Work to pick your role.";

export const PIN_LAUNCHER_I18N = {
  switch_role: "mobileOps.tile.role",
  take_break: "mobileOps.tile.takeBreak",
  resume_work: "mobileOps.tile.resumeWork",
  cleaning_tasks: "mobileOps.tile.cleaningTasks",
  cleaning_task_review: "mobileOps.tile.taskReview",
  team_status: "mobileOps.tile.teamStatus",
  issues: "mobileOps.tile.issues",
  ops_dashboard: "mobileOps.tile.dashboard",
  scan_chronology: "mobileOps.tile.scanChronology",
  payroll: "mobileOps.tile.payroll",
  machines: "mobileOps.tile.machines",
  recording_equipment: "shell.hub.recording_equipment",
  revenue_cost: "mobileOps.tile.revenueCash",
  checklist: "mobileOps.tile.checklist",
  inventory: "mobileOps.tile.inventory",
  my_schedule: "mobileOps.tile.mySchedule",
  my_hours: "mobileOps.tile.myHours",
  my_paystubs: "mobileOps.tile.myPaystubs",
};

export const PIN_LAUNCHER_HELPER_I18N = {
  issues: "mobileOps.tile.issuesHelper",
  team_status: "mobileOps.tile.teamStatusHelper",
  take_break: "mobileOps.tile.takeBreakHelper",
  resume_work: "mobileOps.tile.resumeWorkHelper",
};

export function clockTileLabel(attendance, t = null) {
  const att = attendance && typeof attendance === "object" ? attendance : {};
  if (att.clocked_in === true) return t ? t("mobileOps.tile.clockOut") : "Clock Out";
  if (att.clocked_in === false) return t ? t("mobileOps.tile.clockIn") : "Clock In";
  return t ? t("mobileOps.tile.clock") : "Clock";
}

/**
 * Whether mobile PIN hub Clock In/Out is interactive.
 * Defaults on when the field is absent (backward compatible).
 */
export function isClockAllowedFromHub(attendance) {
  const att = attendance && typeof attendance === "object" ? attendance : {};
  return att.allow_clock_from_hub !== false;
}

/**
 * @param {(key: string) => string} [opts.t] optional translator
 */
export function buildPinLauncherTiles({
  features = {},
  featureOrder = null,
  attendance = null,
  t = null,
} = {}) {
  const feats = features && typeof features === "object" ? features : {};
  const att = attendance && typeof attendance === "object" ? attendance : {};
  const tr = typeof t === "function" ? t : null;

  const tiles = [];

  const requested =
    Array.isArray(featureOrder) && featureOrder.length ? featureOrder : PIN_HOME_FEATURE_ORDER;
  const seen = new Set();
  const order = [];
  for (const id of [...PIN_HOME_FEATURE_ORDER, ...requested]) {
    if (!id || seen.has(id) || id === "clock" || id === "hang_dry") continue;
    seen.add(id);
    order.push(id);
  }

  for (const id of order) {
    const feat = feats[id];
    if (!feat?.allowed || feat?.hidden) continue;

    const meta = PIN_LAUNCHER_META[id] || {
      label: feat.label || id,
      color: "#2d3d9c",
      iconKey: "tasks",
    };
    const i18nKey = PIN_LAUNCHER_I18N[id];
    const helperKey = PIN_LAUNCHER_HELPER_I18N[id];
    const outstanding = Number(feat.outstanding || feat.badge || 0);
    const tile = {
      id,
      label: (tr && i18nKey ? tr(i18nKey) : null) || meta.label || feat.label || id,
      color: meta.color,
      iconKey: meta.iconKey,
      badge: outstanding > 0 ? outstanding : 0,
      group: pinTileGroup(id, feats),
      helper:
        (tr && helperKey ? tr(helperKey) : null) ||
        (id === "issues" ? "Includes Lost & Found" : "") ||
        (id === "team_status" ? "Who's working today" : "") ||
        "",
    };
    if (id === "switch_role" && feat.requires_clock_in && att.clocked_in !== true) {
      tile.requiresClockIn = true;
      tile.disabled = true;
      tile.disabledHelper =
        feat.disabled_helper || feat.disabledHelper || "Clock in at the attendance kiosk first.";
    }
    if (id === "switch_role" && (feat.blocked_reason === "on_break" || att.on_break === true)) {
      // Should be hidden by backend; keep as safety net.
      continue;
    }
    if (id === "resume_work") {
      tile.resumeFromBreak = true;
    }
    // Recording Equipment's server tile state accounts for returns off the clock.
    const needsClock = id !== "recording_equipment" &&
      feat.clock_in_required === true && att.clocked_in !== true;
    if (feat.disabled || needsClock) {
      tile.disabled = true;
      const helper = feat.disabled_helper ||
        feat.disabledHelper ||
        tile.disabledHelper ||
        (needsClock || feat.blocked_reason === "not_clocked_in"
          ? "Clock in at the attendance kiosk first."
          : "");
      tile.disabledHelper = tr && helper === "Clock in at the attendance kiosk first."
        ? tr("mobileOps.kioskClockFirst")
        : tr && id === "checklist" && feat.assigned_today === false && helper === "No maintenance checklist assigned today."
          ? tr("mobileOps.tile.checklistUnassigned")
          : helper;
    }
    tiles.push(tile);
  }

  const clockAllowed = isClockAllowedFromHub(att);
  // Break Mode: do not offer Clock Out from the launcher (Resume Work only).
  if (att.on_break !== true) {
    tiles.push({
      id: "clock",
      label: clockTileLabel(att, tr),
      color: PIN_LAUNCHER_META.clock.color,
      iconKey: PIN_LAUNCHER_META.clock.iconKey,
      href: "attendance",
      group: "attendance",
      disabled: !clockAllowed,
      disabledHelper: clockAllowed
        ? ""
        : tr
          ? tr("mobileOps.clockDisabledHelper")
          : CLOCK_DISABLED_HELPER,
    });
  }

  return tiles;
}

/**
 * Washpro employee home: break and authorized checkout only.
 * Clock in/out stays on the attendance kiosk. VeeWash tiles are unchanged.
 */
export function shapeWashproPinHomeTiles(tiles, { organizationSlug, attendance, t } = {}) {
  if (String(organizationSlug || "").toLowerCase() !== "washpro") return tiles;
  const att = attendance && typeof attendance === "object" ? attendance : {};
  const list = Array.isArray(tiles) ? tiles : [];
  const tr = typeof t === "function" ? t : null;
  if (att.clocked_in === true && att.on_break === true) {
    const next = [];
    const resume = list.find((tile) => tile.id === "resume_work");
    if (resume) {
      next.push({
        ...resume,
        label: tr ? tr("mobileOps.tile.endBreak") : "End Break / Resume Work",
      });
    }
    next.push(...list.filter((tile) => tile.id === "lost_found_report"));
    return next;
  }
  const checkoutTile = list.find((tile) => tile.id === "checkout");
  const rushTile = list.find((tile) => tile.id === "rush_checkout");
  const openCheckout = checkoutTile && !checkoutTile.disabled ? checkoutTile : null;
  const openRush = rushTile && !rushTile.disabled ? rushTile : null;
  const checkoutSource = openCheckout || openRush || checkoutTile || rushTile;
  const next = [];
  let sawCheckout = false;
  for (const tile of list) {
    if (tile.id === "clock" || tile.id === "rush_checkout") continue;
    if (tile.id === "checkout") {
      sawCheckout = true;
      if (checkoutSource) {
        next.push({
          ...checkoutSource,
          id: "checkout",
          label: tr ? tr("mobileOps.tile.checkout") : "Checkout",
        });
      }
      continue;
    }
    if (tile.id === "take_break" && att.clocked_in !== true) {
      next.push({
        ...tile,
        disabled: true,
        disabledHelper: tr
          ? tr("mobileOps.kioskClockFirst")
          : "Clock in at the attendance kiosk first.",
      });
      continue;
    }
    next.push(tile);
  }
  if (!sawCheckout && checkoutSource) {
    next.push({
      ...checkoutSource,
      id: "checkout",
      label: tr ? tr("mobileOps.tile.checkout") : "Checkout",
    });
  }
  return next;
}
