"""Classify portal/scrape bash subprocess failures for bounded diagnostics."""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

FAILURE_CHROMIUM_CRASH = "chromium_crash"
FAILURE_PLAYWRIGHT_HANG = "playwright_hang"
FAILURE_PAGE_NAVIGATION_HANG = "page_navigation_hang"
FAILURE_PROCESS_EXIT = "process_exit"
FAILURE_HOST_TERMINATION = "host_container_termination"
FAILURE_STALL_NO_PROGRESS = "stall_no_progress"
FAILURE_PHASE_TIMEOUT = "phase_timeout"
FAILURE_PARENT_KILL = "parent_kill"
FAILURE_LOGIN_REQUIRED = "login_required"
FAILURE_EMPTY_TICKET_TABLE = "empty_ticket_table"
FAILURE_LEGITIMATE_EMPTY_SHIP_WINDOW = "legitimate_empty_ship_window"
FAILURE_UNEXPECTED_EMPTY_TABLE = "unexpected_empty_table"
FAILURE_EXTRACTION = "extraction_failure"

_LOGIN_PATTERNS = (
    re.compile(r"Not logged in", re.I),
    re.compile(r"/accounts/login", re.I),
)
_EMPTY_TABLE_PATTERNS = (
    re.compile(r"No tickets extracted", re.I),
    re.compile(r"no table rows on page 1", re.I),
)
_NAV_FAILURE_PATTERNS = (
    re.compile(r"page\.goto_exhausted", re.I),
    re.compile(r"navigation timeout", re.I),
    re.compile(r"net::err_", re.I),
)
_EMPTY_CLASS_RE = re.compile(r"EMPTY_TABLE_CLASS=([a-z_]+)", re.I)

_SIGSEGV_PATTERNS = (
    re.compile(r"received signal\s+11", re.I),
    re.compile(r"\bsigsegv\b", re.I),
    re.compile(r"segmentation fault", re.I),
    re.compile(r"trace/breakpoint trap", re.I),
)
_PLAYWRIGHT_HANG_PATTERNS = (
    re.compile(r"playwright.*timeout", re.I),
    re.compile(r"waiting for (?:locator|selector|function)", re.I),
    re.compile(r"page\.wait_for", re.I),
    re.compile(r"browser\.close", re.I),
    re.compile(r"expandRowAndReadBag_timeout", re.I),
    re.compile(r"\[portal-diag\].*op=expandRowAndReadBag", re.I),
)
_NAV_HANG_PATTERNS = (
    re.compile(r"page\.goto", re.I),
    re.compile(r"navigation timeout", re.I),
    re.compile(r"waiting for navigation", re.I),
    re.compile(r"net::err_", re.I),
    re.compile(r"domcontentloaded", re.I),
    re.compile(r"\[portal-diag\].*op=page\.goto", re.I),
)
_HOST_TERM_PATTERNS = (
    re.compile(r"\bkilled\b", re.I),
    re.compile(r"oom", re.I),
    re.compile(r"out of memory", re.I),
    re.compile(r"container.*terminated", re.I),
)
_PORTAL_DIAG_RE = re.compile(r"\[portal-diag\]\s*(.+)")


def _tail_text(lines: Sequence[str], *, limit: int = 40) -> str:
    return "\n".join(str(l).strip() for l in (lines or [])[-limit:] if str(l).strip())


def _match_any(patterns: Sequence[re.Pattern[str]], text: str) -> bool:
    return any(p.search(text) for p in patterns)


def _parse_portal_diag_fields(lines: Sequence[str] | None) -> dict[str, str]:
    """Parse the most recent [portal-diag] key=value line from scraper stdout."""
    for line in reversed(list(lines or [])):
        m = _PORTAL_DIAG_RE.search(str(line))
        if not m:
            continue
        fields: dict[str, str] = {}
        for part in m.group(1).split():
            if "=" not in part:
                continue
            key, val = part.split("=", 1)
            key = key.strip()
            if key:
                fields[key] = val.strip()
        if fields:
            return fields
    return {}


def _enrich_outcome_from_diag(
    outcome: dict[str, Any], lines: Sequence[str] | None
) -> dict[str, Any]:
    diag = _parse_portal_diag_fields(lines)
    if not diag:
        return outcome
    out = dict(outcome)
    out["portal_diag"] = diag
    if diag.get("op"):
        out["last_playwright_operation"] = diag["op"]
    if diag.get("url"):
        out["page_url"] = diag["url"]
    if diag.get("page"):
        out["page_num"] = diag["page"]
    if diag.get("ticket"):
        out["ticket_index"] = diag["ticket"]
    if diag.get("tr"):
        out["row_hint"] = diag["tr"]
    if diag.get("error"):
        out["diag_error"] = diag["error"]
    return out


def classify_subprocess_failure(
    *,
    returncode: int,
    timed_out: bool = False,
    stalled: bool = False,
    killed_by_parent: bool = False,
    last_log_lines: Sequence[str] | None = None,
    elapsed_sec: float | None = None,
) -> dict[str, Any]:
    """Map subprocess wait status + log tail to a stable failure_class."""
    tail = _tail_text(last_log_lines or [])
    signal: int | None = None
    if returncode is not None and returncode < 0:
        signal = -int(returncode)

    if timed_out:
        return _enrich_outcome_from_diag(
            {
                "failure_class": FAILURE_PHASE_TIMEOUT,
                "returncode": returncode,
                "signal": signal,
                "elapsed_sec": elapsed_sec,
                "log_tail": tail,
            },
            last_log_lines,
        )

    evidence_class = classify_from_exit_and_evidence(returncode, tail)
    if evidence_class:
        return _enrich_outcome_from_diag(
            {
                "failure_class": evidence_class,
                "returncode": returncode,
                "signal": signal,
                "elapsed_sec": elapsed_sec,
                "log_tail": tail,
                "operator_action": operator_action_for_class(evidence_class),
            },
            last_log_lines,
        )

    if stalled or returncode == -2:
        if _match_any(_NAV_HANG_PATTERNS, tail):
            failure_class = FAILURE_PAGE_NAVIGATION_HANG
        elif _match_any(_PLAYWRIGHT_HANG_PATTERNS, tail):
            failure_class = FAILURE_PLAYWRIGHT_HANG
        else:
            failure_class = FAILURE_STALL_NO_PROGRESS
        return _enrich_outcome_from_diag(
            {
                "failure_class": failure_class,
                "returncode": returncode,
                "signal": signal,
                "elapsed_sec": elapsed_sec,
                "log_tail": tail,
            },
            last_log_lines,
        )

    if signal == 11 or _match_any(_SIGSEGV_PATTERNS, tail):
        return _enrich_outcome_from_diag(
            {
                "failure_class": FAILURE_CHROMIUM_CRASH,
                "returncode": returncode,
                "signal": signal,
                "elapsed_sec": elapsed_sec,
                "log_tail": tail,
            },
            last_log_lines,
        )

    if signal in (9, 15) and killed_by_parent:
        return _enrich_outcome_from_diag(
            {
                "failure_class": FAILURE_PARENT_KILL,
                "returncode": returncode,
                "signal": signal,
                "elapsed_sec": elapsed_sec,
                "log_tail": tail,
            },
            last_log_lines,
        )

    if signal in (9, 15) or _match_any(_HOST_TERM_PATTERNS, tail):
        return _enrich_outcome_from_diag(
            {
                "failure_class": FAILURE_HOST_TERMINATION,
                "returncode": returncode,
                "signal": signal,
                "elapsed_sec": elapsed_sec,
                "log_tail": tail,
            },
            last_log_lines,
        )

    if _match_any(_PLAYWRIGHT_HANG_PATTERNS, tail) and returncode != 0:
        return _enrich_outcome_from_diag(
            {
                "failure_class": FAILURE_PLAYWRIGHT_HANG,
                "returncode": returncode,
                "signal": signal,
                "elapsed_sec": elapsed_sec,
                "log_tail": tail,
            },
            last_log_lines,
        )

    # Successful page.goto logs are not navigation failures. Only treat a
    # non-zero exit as a navigation hang when the log shows an actual goto failure.
    if _match_any(_NAV_FAILURE_PATTERNS, tail) and returncode != 0:
        return _enrich_outcome_from_diag(
            {
                "failure_class": FAILURE_PAGE_NAVIGATION_HANG,
                "returncode": returncode,
                "signal": signal,
                "elapsed_sec": elapsed_sec,
                "log_tail": tail,
            },
            last_log_lines,
        )

    return _enrich_outcome_from_diag(
        {
            "failure_class": FAILURE_PROCESS_EXIT if returncode not in (0, None) else None,
            "returncode": returncode,
            "signal": signal,
            "elapsed_sec": elapsed_sec,
            "log_tail": tail,
        },
        last_log_lines,
    )


def classify_from_exit_and_evidence(returncode: int | None, tail: str) -> str | None:
    """Prefer the subprocess exit code and explicit scraper evidence."""
    text = tail or ""
    empty_match = _EMPTY_CLASS_RE.search(text)
    empty_kind = empty_match.group(1).lower() if empty_match else ""

    if returncode == 3 or _match_any(_LOGIN_PATTERNS, text):
        return FAILURE_LOGIN_REQUIRED
    if returncode == 2 or _match_any(_EMPTY_TABLE_PATTERNS, text):
        if empty_kind == FAILURE_LEGITIMATE_EMPTY_SHIP_WINDOW:
            return FAILURE_LEGITIMATE_EMPTY_SHIP_WINDOW
        if empty_kind == FAILURE_UNEXPECTED_EMPTY_TABLE:
            return FAILURE_UNEXPECTED_EMPTY_TABLE
        return FAILURE_EMPTY_TICKET_TABLE
    if returncode not in (0, None) and re.search(r"extraction failed|ticket walk failed", text, re.I):
        return FAILURE_EXTRACTION
    return None


def operator_action_for_class(failure_class: str | None) -> str | None:
    mapping = {
        FAILURE_LOGIN_REQUIRED: "Refresh the Rinse portal session after approval. Do not treat this as a scan-quality problem.",
        FAILURE_UNEXPECTED_EMPTY_TABLE: "Inspect the captured empty-table diagnostic. Previous successful scrapes still had tickets.",
        FAILURE_LEGITIMATE_EMPTY_SHIP_WINDOW: "Confirm the ship-to-vendor window is actually empty before retrying.",
        FAILURE_EMPTY_TICKET_TABLE: "Inspect empty-table diagnostics. Do not change selectors without evidence.",
        FAILURE_PAGE_NAVIGATION_HANG: "Retry later. This is a portal navigation failure.",
        FAILURE_EXTRACTION: "Inspect ticket expansion logs. Selectors stay unchanged until evidence shows they failed.",
    }
    return mapping.get(str(failure_class or ""))


def classify_stored_failure(error_message: str | None) -> str | None:
    """Map a persisted scrape error back to the operator class."""
    text = str(error_message or "")
    if not text:
        return None
    if "login_required" in text or text.startswith("Not logged in"):
        return FAILURE_LOGIN_REQUIRED
    if "unexpected_empty_table" in text or text.startswith("Unexpected empty ticket table"):
        return FAILURE_UNEXPECTED_EMPTY_TABLE
    if "legitimate_empty_ship_window" in text or text.startswith("Empty ship window"):
        return FAILURE_LEGITIMATE_EMPTY_SHIP_WINDOW
    if "empty_ticket_table" in text or text.startswith("No tickets extracted"):
        return FAILURE_EMPTY_TICKET_TABLE
    if "page_navigation_hang" in text or text.startswith("Portal navigation failed"):
        return FAILURE_PAGE_NAVIGATION_HANG
    if "extraction_failure" in text or text.startswith("Ticket extraction failed"):
        return FAILURE_EXTRACTION
    return None


def scrape_alert_from_run(run: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Build an operator alert from one already-loaded scrape run."""
    if not isinstance(run, Mapping):
        return None
    status = str(run.get("status") or "")
    error = str(run.get("error_message") or "")
    failure_class = classify_stored_failure(error)
    if status != "failed" and not failure_class:
        return {
            "run_id": run.get("id"),
            "status": status,
            "failure_class": None,
            "alert": False,
        }
    action = operator_action_for_class(failure_class)
    if failure_class == FAILURE_LOGIN_REQUIRED:
        action = "Session refresh needs approval. Do not change employee scanning."
    return {
        "run_id": run.get("id"),
        "status": status,
        "failure_class": failure_class,
        "error_message": error or None,
        "alert": status == "failed",
        "operator_action": action,
        "portal_rows_count": run.get("portal_rows_count"),
    }


def public_failure_message(outcome: Mapping[str, Any] | None, fallback: str) -> str:
    if not outcome:
        return fallback
    failure_class = str(outcome.get("failure_class") or "").strip()
    if not failure_class:
        return fallback
    labels = {
        FAILURE_LOGIN_REQUIRED: "Not logged in",
        FAILURE_EMPTY_TICKET_TABLE: "No tickets extracted",
        FAILURE_UNEXPECTED_EMPTY_TABLE: "Unexpected empty ticket table",
        FAILURE_LEGITIMATE_EMPTY_SHIP_WINDOW: "Empty ship window",
        FAILURE_PAGE_NAVIGATION_HANG: "Portal navigation failed",
        FAILURE_EXTRACTION: "Ticket extraction failed",
        FAILURE_PLAYWRIGHT_HANG: "Playwright hang",
        FAILURE_PHASE_TIMEOUT: "Scrape timed out",
        FAILURE_STALL_NO_PROGRESS: "Scrape stalled",
        FAILURE_CHROMIUM_CRASH: "Chromium crashed",
    }
    label = labels.get(failure_class, failure_class)
    return f"{label} ({failure_class})"


def merge_portal_subprocess_outcome(
    detail: Mapping[str, Any] | None,
    outcome: Mapping[str, Any] | None,
    *,
    stage: str = "portal_scrape",
) -> dict[str, Any]:
    merged = dict(detail or {})
    if outcome:
        merged["portal_subprocess_outcome"] = {**dict(outcome), "stage": stage}
    return merged
