"""Sprint 4: Read-only Gmail OAuth (gmail.readonly).

Security model:
- Client ID & Client Secret live ONLY in backend/.env (never a credentials JSON file on disk).
- OAuth user token is cached in gitignored backend/data/gmail_token.json (0o600 on POSIX) so
  server restarts auto-load & auto-refresh silently without forcing browser consent every time.
- If the refresh token itself expires/revokes, sets needs_reauth=True cleanly so the UI links
  straight back to Configuration -> Quotas & Gmail for a 1-click refresh.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from sqlmodel import Session

from .. import config as app_cfg
from ..models import Profile, utcnow
from .alert_parser import extract_job_candidates_from_alert
from .alert_resolver import resolve_alert_jobs
from .app_config import get_personal_config, get_setting, set_setting
from .ats import infer_work_mode
from .ats_sync import PUBLIC_SYNC_ATS
from .ingestion import RawJobPosting, RejectionCollector, ingest_postings, record_sync_run
from .scoring import evaluate_location_match, hard_mismatch_code, is_go_role, matches_eng_title

logger = logging.getLogger(__name__)

GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
DEFAULT_GMAIL_LABEL = "JobAlerts"
DEFAULT_LOOKBACK_DAYS = 7
MAX_PROCESSED_IDS = 1500
_SAFE_LABEL_RE = re.compile(r"^[A-Za-z0-9_./ -]{1,80}$")

_TOKEN_LOCK = threading.Lock()
_SESSION_CREDS: Any = None


def token_path() -> Path:
    data_dir = Path(os.getenv("DATA_DIR", str(app_cfg.DATA_DIR))).resolve()
    return data_dir / "gmail_token.json"


def _get_env_oauth_config() -> dict[str, Any] | None:
    client_id = os.getenv("GMAIL_CLIENT_ID", "").strip()
    client_secret = os.getenv("GMAIL_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        return None
    return {
        "installed": {
            "client_id": client_id,
            "client_secret": client_secret,
            "project_id": os.getenv("GMAIL_PROJECT_ID", "").strip() or "job-applier",
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
            "redirect_uris": ["http://localhost"],
        }
    }


def _persist_token(creds: Any) -> None:
    tok_p = token_path()
    tok_p.parent.mkdir(parents=True, exist_ok=True)
    tmp_p = tok_p.with_suffix(".json.tmp")
    fd = os.open(str(tmp_p), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(creds.to_json())
    except Exception:
        try:
            tmp_p.unlink()
        except OSError:
            pass
        raise
    os.replace(str(tmp_p), str(tok_p))
    try:
        os.chmod(tok_p, 0o600)
    except OSError:
        pass


def _sanitize_label(label: str | None) -> str:
    cleaned = (label or DEFAULT_GMAIL_LABEL).strip()
    if not _SAFE_LABEL_RE.match(cleaned):
        raise ValueError("Label may only contain letters, numbers, spaces, '/', '-', '_', or '.'.")
    return cleaned


def get_gmail_config(session: Session) -> dict[str, Any]:
    pcfg = get_personal_config(session)
    label = str(get_setting(session, "gmail_label", pcfg.gmail_alert_label) or pcfg.gmail_alert_label).strip()
    try:
        days = max(1, min(60, int(get_setting(session, "gmail_lookback_days", pcfg.gmail_lookback_days) or pcfg.gmail_lookback_days)))
    except (TypeError, ValueError):
        days = pcfg.gmail_lookback_days
    return {"label": label, "lookback_days": days, "max_messages": int(pcfg.gmail_max_messages)}


def save_gmail_config(session: Session, *, label: str | None = None, lookback_days: int | None = None) -> dict[str, Any]:
    if label is not None:
        set_setting(session, "gmail_label", _sanitize_label(label))
    if lookback_days is not None:
        set_setting(session, "gmail_lookback_days", max(1, min(60, int(lookback_days))))
    return get_gmail_config(session)


def _packages_available() -> bool:
    try:
        import google.auth  # noqa: F401
        import google_auth_oauthlib  # noqa: F401
        import googleapiclient  # noqa: F401
        return True
    except ImportError:
        return False


def _has_active_token() -> bool:
    with _TOKEN_LOCK:
        if _SESSION_CREDS is not None:
            return bool(getattr(_SESSION_CREDS, "valid", False) or getattr(_SESSION_CREDS, "refresh_token", None))
    return token_path().exists()


def _load_credentials(session: Session | None = None):
    """Load OAuth token from RAM or data/gmail_token.json, auto-refreshing & atomically replacing when expired."""
    global _SESSION_CREDS
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    with _TOKEN_LOCK:
        creds = _SESSION_CREDS
        if creds is None:
            tok_p = token_path()
            if not tok_p.exists():
                if session is not None:
                    set_setting(session, "gmail_needs_reauth", True)
                raise FileNotFoundError("Gmail is not authorized yet. Run gmail_sync --auth once.")
            creds = Credentials.from_authorized_user_file(str(tok_p), GMAIL_SCOPES)

        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                _persist_token(creds)
                if session is not None:
                    set_setting(session, "gmail_needs_reauth", False)
                    set_setting(session, "gmail_last_error", "")
            except RefreshError as exc:
                _SESSION_CREDS = None
                if session is not None:
                    set_setting(session, "gmail_needs_reauth", True)
                    set_setting(session, "gmail_last_error", "Gmail refresh token expired or revoked — re-run gmail_sync --auth.")
                raise ValueError("Gmail refresh token expired or revoked — re-run gmail_sync --auth.") from exc

        if not creds or not creds.valid:
            if session is not None:
                set_setting(session, "gmail_needs_reauth", True)
            raise ValueError("Gmail OAuth token invalid — re-run gmail_sync --auth.")

        if session is not None:
            set_setting(session, "gmail_needs_reauth", False)
            set_setting(session, "gmail_last_error", "")
        _SESSION_CREDS = creds
        return creds


def warmup_gmail_session(session: Session) -> bool:
    """Called at FastAPI startup: silently loads & auto-refreshes cached token if present."""
    if not _packages_available() or _get_env_oauth_config() is None:
        return False
    if not token_path().exists():
        return False
    try:
        _load_credentials(session)
        logger.info("Gmail OAuth token warmed up & valid", extra={"source": "gmail_alert"})
        return True
    except Exception as exc:
        logger.warning("Gmail OAuth warmup needs re-auth", extra={"source": "gmail_alert", "error": str(exc)})
        return False


def get_gmail_status(session: Session) -> dict[str, Any]:
    """Return safe connection metadata — NEVER returns client secrets or OAuth tokens."""
    cfg = get_gmail_config(session)
    processed = get_setting(session, "gmail_processed_ids", [])
    email_addr = str(get_setting(session, "gmail_account_email", "") or "")
    last_sync_at = get_setting(session, "gmail_last_sync_at", None)
    last_error = str(get_setting(session, "gmail_last_error", "") or "")
    needs_reauth = bool(get_setting(session, "gmail_needs_reauth", False))
    cred_ok = _get_env_oauth_config() is not None
    tok_ok = _has_active_token()
    connected = cred_ok and tok_ok and not needs_reauth
    return {
        "packages_installed": _packages_available(),
        "credentials_present": cred_ok,
        "token_present": tok_ok,
        "connected": connected,
        "needs_reauth": needs_reauth or (cred_ok and not tok_ok),
        "storage_mode": "env_client_file_token_auto_refresh",
        "email": email_addr if connected else "",
        "label": cfg["label"],
        "lookback_days": cfg["lookback_days"],
        "processed_count": len(processed) if isinstance(processed, list) else 0,
        "last_sync_at": last_sync_at,
        "last_error": last_error,
        "scopes": GMAIL_SCOPES,
        "credentials_path": "backend/.env (client ID/secret) + backend/data/gmail_token.json (auto-refresh token)",
        "setup_steps": [
            "1. GMAIL_CLIENT_ID & GMAIL_CLIENT_SECRET live in backend/.env (no credentials JSON on disk).",
            f"2. Gmail filter applies label '{cfg['label']}' to job alerts (LinkedIn, Naukri, Instahyre, Wellfound, Cutshort).",
            "3. Run `python -m app.services.gmail_sync --auth` once inside backend/ if token is missing or revoked — server startup & sync auto-refresh silently thereafter.",
        ],
    }


def run_gmail_oauth_flow(session: Session) -> dict[str, Any]:
    """Run Desktop OAuth browser consent from .env config, cache token in RAM + gitignored data/gmail_token.json."""
    global _SESSION_CREDS

    if not _packages_available():
        msg = "Google OAuth libraries missing. Install google-api-python-client google-auth-oauthlib google-auth-httplib2."
        set_setting(session, "gmail_last_error", msg)
        raise RuntimeError(msg)

    client_cfg = _get_env_oauth_config()
    if client_cfg is None:
        msg = "Missing GMAIL_CLIENT_ID or GMAIL_CLIENT_SECRET in backend/.env."
        set_setting(session, "gmail_last_error", msg)
        raise ValueError(msg)

    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    flow = InstalledAppFlow.from_client_config(client_cfg, GMAIL_SCOPES)
    creds = flow.run_local_server(
        port=0,
        open_browser=True,
        authorization_prompt_message="Open this URL to approve read-only Gmail access:\n{url}\n",
    )
    _persist_token(creds)
    with _TOKEN_LOCK:
        _SESSION_CREDS = creds

    svc = build("gmail", "v1", credentials=creds, cache_discovery=False)
    prof = svc.users().getProfile(userId="me").execute()
    email_addr = str(prof.get("emailAddress") or "")
    set_setting(session, "gmail_account_email", email_addr)
    set_setting(session, "gmail_needs_reauth", False)
    set_setting(session, "gmail_last_error", "")
    logger.info("Saved & activated auto-refreshing Gmail OAuth token", extra={"source": "gmail_alert", "email": email_addr})
    return {"connected": True, "email": email_addr, "storage_mode": "env_client_file_token_auto_refresh"}


def disconnect_gmail(session: Session) -> dict[str, Any]:
    """Clear both RAM token and cached backend/data/gmail_token.json (leaves .env intact)."""
    global _SESSION_CREDS
    with _TOKEN_LOCK:
        _SESSION_CREDS = None
    tok_p = token_path()
    if tok_p.exists():
        tok_p.unlink()
    set_setting(session, "gmail_account_email", "")
    set_setting(session, "gmail_needs_reauth", True)
    set_setting(session, "gmail_last_error", "")
    return get_gmail_status(session)


def extract_email_body(payload: dict[str, Any] | None) -> str:
    """Recursively decode text/html and text/plain MIME bodies from a Gmail API message payload."""
    if not isinstance(payload, dict):
        return ""
    parts_out: list[str] = []

    def _walk(node: dict[str, Any]) -> None:
        mime = str(node.get("mimeType") or "").lower()
        body = node.get("body") or {}
        data = body.get("data")
        if data and mime in {"text/html", "text/plain"}:
            try:
                raw = base64.urlsafe_b64decode(str(data).encode("ascii"))
                parts_out.append(raw.decode("utf-8", errors="replace"))
            except (ValueError, UnicodeDecodeError):
                pass
        for child in node.get("parts") or []:
            if isinstance(child, dict):
                _walk(child)

    _walk(payload)
    return "\n\n".join(parts_out)


def _header_value(headers: list[dict[str, Any]] | None, name: str) -> str:
    target = name.lower()
    for h in headers or []:
        if str(h.get("name") or "").lower() == target:
            return str(h.get("value") or "")
    return ""


def _build_query(label: str, lookback_days: int) -> str:
    safe = _sanitize_label(label)
    quoted = f'"{safe}"' if " " in safe else safe
    return f"label:{quoted} newer_than:{max(1, min(60, int(lookback_days)))}d"


def _list_all_message_refs(
    svc: Any,
    q: str,
    max_total: int,
    *,
    collector: RejectionCollector | None = None,
    label: str = "",
) -> list[dict[str, Any]]:
    """Follow Gmail API nextPageToken until max_total cap or no more pages, logging each page separately."""
    refs: list[dict[str, Any]] = []
    page_token: str | None = None
    target = max(1, int(max_total))
    page_num = 0
    stop_reason = "exhausted"
    est_total: int | None = None
    while len(refs) < target:
        req_kw: dict[str, Any] = {"userId": "me", "q": q, "maxResults": min(100, target - len(refs))}
        if page_token:
            req_kw["pageToken"] = page_token
        listed = svc.users().messages().list(**req_kw).execute()
        batch = list(listed.get("messages") or [])
        if listed.get("resultSizeEstimate") is not None:
            try:
                est_total = int(listed["resultSizeEstimate"])
            except (TypeError, ValueError):
                pass
        if not batch:
            stop_reason = "empty_page"
            break
        page_num += 1
        page_token = listed.get("nextPageToken")
        cap_hit = bool(page_token and (len(refs) + len(batch)) >= target)
        if collector:
            collector.record_page(
                page_num,
                offset=len(refs),
                returned=len(batch),
                total_available=est_total,
                label=label,
                note="cap_reached" if cap_hit else "",
            )
        refs.extend(batch)
        if not page_token:
            stop_reason = "exhausted"
            break
        if len(refs) >= target:
            stop_reason = "cap_reached"
            break
    if collector:
        collector.finish_pagination(
            stop_reason=stop_reason,
            total_available=est_total if stop_reason == "cap_reached" else None,
            total_returned=len(refs[:target]),
        )
    return refs[:target]


def sync_gmail_alerts(
    session: Session,
    profile: Profile | None = None,
    *,
    label: str | None = None,
    lookback_days: int | None = None,
    max_messages: int | None = None,
    auto_resolve: bool = True,
    service_override: Any = None,
) -> dict[str, Any]:
    """Read-only sync of job-alert emails from a single Gmail label, then auto-resolve GCC/Product portals."""
    t0 = time.monotonic()
    pcfg = get_personal_config(session)
    cfg = get_gmail_config(session)
    use_label = _sanitize_label(label or cfg["label"])
    use_days = max(1, min(60, int(lookback_days if lookback_days is not None else cfg["lookback_days"])))
    use_max = max(1, min(250, int(max_messages if max_messages is not None else pcfg.gmail_max_messages)))

    collector = RejectionCollector("gmail_alert", f"label:{use_label}")
    try:
        if service_override is not None:
            svc = service_override
        else:
            if not _packages_available():
                raise RuntimeError("Google OAuth libraries missing in backend/.venv.")
            from googleapiclient.discovery import build

            creds = _load_credentials(session)
            svc = build("gmail", "v1", credentials=creds, cache_discovery=False)

        query = _build_query(use_label, use_days)
        msg_refs = _list_all_message_refs(svc, query, use_max, collector=collector, label="primary")
        # Guarantee Naukri/Indeed/Instahyre aren't crowded out AND catch Indeed emails routed to Updates (no label restriction)!
        if service_override is None:
            seen_mids = {str(r.get("id") or "") for r in msg_refs}
            try:
                sec_q = f"{query} (from:naukri.com OR from:indeed.com OR from:instahyre.com)"
                for r in _list_all_message_refs(svc, sec_q, 100, collector=collector, label="naukri_indeed_instahyre"):
                    rmid = str(r.get("id") or "")
                    if rmid and rmid not in seen_mids:
                        seen_mids.add(rmid)
                        msg_refs.append(r)
            except Exception as exc:
                logger.warning("Secondary Gmail sender query skipped", extra={"source": "gmail_alert", "error": str(exc)})
            indeed_senders = [s.strip() for s in (pcfg.gmail_indeed_senders or []) if s.strip()]
            if indeed_senders:
                try:
                    ind_from = " OR ".join(f"from:{s}" for s in indeed_senders)
                    ind_q = f"({ind_from}) newer_than:{use_days}d"
                    for r in _list_all_message_refs(svc, ind_q, 100, collector=collector, label="indeed_unlabeled"):
                        rmid = str(r.get("id") or "")
                        if rmid and rmid not in seen_mids:
                            seen_mids.add(rmid)
                            msg_refs.append(r)
                except Exception as exc:
                    logger.warning("Unlabeled Indeed Gmail query skipped", extra={"source": "gmail_alert", "error": str(exc)})
    except Exception as exc:
        msg = f"Gmail sync error: {exc}"
        set_setting(session, "gmail_last_error", msg[:400])
        record_sync_run(
            session,
            source_name="gmail_alert",
            company_name=f"label:{use_label}",
            status="error",
            duration_ms=int((time.monotonic() - t0) * 1000),
            error=msg[:500],
            page_logs_json=collector.page_logs_json(),
        )
        return {
            "label": use_label,
            "emails_checked": 0,
            "emails_skipped_dup": 0,
            "fetched": 0,
            "added": 0,
            "merged": 0,
            "filtered_out": 0,
            "error": msg,
        }

    prev_ids_raw = get_setting(session, "gmail_processed_ids", [])
    processed_list = [str(x) for x in prev_ids_raw] if isinstance(prev_ids_raw, list) else []
    processed_set = set(processed_list)

    emails_checked = 0
    emails_dup = 0
    postings: list[RawJobPosting] = []
    seen_urls: set[str] = set()

    for ref in msg_refs:
        mid = str(ref.get("id") or "")
        if not mid:
            continue
        if mid in processed_set:
            emails_dup += 1
            continue
        try:
            full = svc.users().messages().get(userId="me", id=mid, format="full").execute()
            payload = full.get("payload") or {}
            headers = payload.get("headers") or []
            subject = _header_value(headers, "Subject")
            sender = _header_value(headers, "From")
            body = extract_email_body(payload)
            cands = extract_job_candidates_from_alert(body, subject=subject)
            emails_checked += 1
            for c in cands:
                u = str(c.get("url") or "").strip()
                if not u or u in seen_urls:
                    continue
                seen_urls.add(u)
                title = str(c.get("title") or "").strip()
                company = str(c.get("company_name") or "Unknown Company").strip()
                loc = str(c.get("location") or "").strip()
                yoe_hint = str(c.get("yoe_hint") or "").strip()
                snippet = str(c.get("snippet") or "").strip()
                ats = str(c.get("ats_type") or "custom")
                jd_stub = " ".join(
                    p for p in (
                        f"Gmail alert ({sender} · {subject[:100]}).",
                        f"Experience: {yoe_hint}." if yoe_hint else "",
                        snippet,
                    ) if p
                ).strip()

                if not title or title.startswith("Job Posting ("):
                    collector.add("missing_fields", company_name=company, url=u, title_raw=title, location_raw=loc)
                    continue
                if loc:
                    loc_ok, loc_conf = evaluate_location_match(loc, f"{subject} {snippet}", cfg=pcfg)
                    if not loc_ok:
                        collector.add("not_blr", company_name=company, url=u, title_raw=title, location_raw=loc)
                        continue
                else:
                    loc_conf = ""
                if not matches_eng_title(title, cfg=pcfg):
                    collector.add("title_miss", company_name=company, url=u, title_raw=title, location_raw=loc)
                    continue
                if not is_go_role(title, jd_stub, cfg=pcfg):
                    bad_t, _bad_msg, bad_code = hard_mismatch_code(title, jd_stub, cfg=pcfg)
                    if bad_t:
                        collector.add(bad_code or "hard_mismatch_title", company_name=company, url=u, title_raw=title, location_raw=loc)
                        continue

                kind = "direct_ats" if (ats in PUBLIC_SYNC_ATS or ats in {"workday", "icims"}) else "board"
                sub_src = str(c.get("sub_source") or "").strip().lower() or (
                    ats if ats in {"indeed", "linkedin", "naukri", "instahyre", "wellfound", "cutshort"} else None
                )
                comp_hint = str(c.get("comp_hint") or "").strip()
                postings.append(RawJobPosting(
                    source_name="gmail_alert",
                    sub_source=sub_src,
                    external_id=mid,
                    company_name=company,
                    title=title,
                    location=loc,
                    work_mode=infer_work_mode(loc, jd_stub),
                    apply_url=u,
                    source_url=u,
                    salary_text=comp_hint,
                    jd_raw=jd_stub,
                    ats_type=ats,
                    primary_apply_kind=kind,
                    location_confidence=loc_conf,
                ))
            processed_list.append(mid)
            processed_set.add(mid)
        except Exception as exc:
            logger.warning("Failed to parse Gmail message", extra={"source": "gmail_alert", "message_id": mid, "error": str(exc)})

    stats = ingest_postings(
        session,
        postings,
        profile=profile,
        source_label="gmail_alert",
        collector=collector,
    )
    set_setting(session, "gmail_processed_ids", processed_list[-MAX_PROCESSED_IDS:])
    set_setting(session, "gmail_last_sync_at", utcnow().isoformat())
    set_setting(session, "gmail_last_error", "")
    set_setting(session, "gmail_needs_reauth", False)

    # Auto-resolve GCC / Product alert stubs -> expand ATS watchlist & upgrade to full official JDs!
    resolve_summary: dict[str, Any] = {}
    if auto_resolve and service_override is None and stats["added"] > 0:
        try:
            resolve_summary = resolve_alert_jobs(session, profile, max_jobs=15, max_new_probes=10)
        except Exception as exc:
            logger.warning("Alert resolver post-hook failed", extra={"source": "alert_resolver", "error": str(exc)})

    record_sync_run(
        session,
        source_name="gmail_alert",
        company_name=f"label:{use_label} ({emails_checked} emails)",
        status="ok",
        fetched=len(postings),
        added=stats["added"],
        merged=stats["merged"],
        filtered=stats["filtered_out"],
        duration_ms=int((time.monotonic() - t0) * 1000),
        rejection_counts=collector.counts,
        rejection_samples=collector.samples,
        page_logs_json=collector.page_logs_json(),
    )
    return {
        "label": use_label,
        "emails_checked": emails_checked,
        "emails_skipped_dup": emails_dup,
        "fetched": len(postings),
        "added": stats["added"],
        "merged": stats["merged"],
        "filtered_out": stats["filtered_out"],
        "resolved": resolve_summary,
        "error": None,
    }


def plan_gmail_sync(session: Session) -> dict[str, Any]:
    """Snapshot Gmail settings, processed IDs, and refreshed OAuth creds on main thread (ZERO Session in worker)."""
    pcfg = get_personal_config(session)
    cfg = get_gmail_config(session)
    prev_ids_raw = get_setting(session, "gmail_processed_ids", [])
    processed_list = [str(x) for x in prev_ids_raw] if isinstance(prev_ids_raw, list) else []
    creds = _load_credentials(session)
    return {
        "pcfg": pcfg,
        "label": _sanitize_label(cfg["label"]),
        "lookback_days": max(1, min(60, int(cfg["lookback_days"]))),
        "max_messages": max(1, min(250, int(pcfg.gmail_max_messages))),
        "processed_list": processed_list,
        "creds": creds,
    }


def fetch_gmail_alerts_batch(plan: dict[str, Any]) -> dict[str, Any]:
    """Pure Gmail API read (ZERO DB session access — safe in worker thread!)."""
    t0 = time.monotonic()
    pcfg = plan["pcfg"]
    use_label = plan["label"]
    use_days = plan["lookback_days"]
    use_max = plan["max_messages"]
    processed_list = list(plan["processed_list"])
    processed_set = set(processed_list)
    collector = RejectionCollector("gmail_alert", f"label:{use_label}")

    try:
        if not _packages_available():
            raise RuntimeError("Google OAuth libraries missing in backend/.venv.")
        from googleapiclient.discovery import build

        svc = build("gmail", "v1", credentials=plan["creds"], cache_discovery=False)
        query = _build_query(use_label, use_days)
        msg_refs = _list_all_message_refs(svc, query, use_max, collector=collector, label="primary")
        seen_mids = {str(r.get("id") or "") for r in msg_refs}
        try:
            sec_q = f"{query} (from:naukri.com OR from:indeed.com OR from:instahyre.com)"
            for r in _list_all_message_refs(svc, sec_q, 100, collector=collector, label="naukri_indeed_instahyre"):
                rmid = str(r.get("id") or "")
                if rmid and rmid not in seen_mids:
                    seen_mids.add(rmid)
                    msg_refs.append(r)
        except Exception as exc:
            logger.warning("Secondary Gmail sender query skipped", extra={"source": "gmail_alert", "error": str(exc)})
        indeed_senders = [s.strip() for s in (pcfg.gmail_indeed_senders or []) if s.strip()]
        if indeed_senders:
            try:
                ind_from = " OR ".join(f"from:{s}" for s in indeed_senders)
                ind_q = f"({ind_from}) newer_than:{use_days}d"
                for r in _list_all_message_refs(svc, ind_q, 100, collector=collector, label="indeed_unlabeled"):
                    rmid = str(r.get("id") or "")
                    if rmid and rmid not in seen_mids:
                        seen_mids.add(rmid)
                        msg_refs.append(r)
            except Exception as exc:
                logger.warning("Unlabeled Indeed Gmail query skipped", extra={"source": "gmail_alert", "error": str(exc)})
    except Exception as exc:
        return {
            "label": use_label,
            "status": "error",
            "error": f"Gmail sync error: {exc}",
            "postings": [],
            "emails_checked": 0,
            "emails_skipped_dup": 0,
            "processed_list": processed_list,
            "collector": collector,
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }

    emails_checked = 0
    emails_dup = 0
    postings: list[RawJobPosting] = []
    seen_urls: set[str] = set()

    for ref in msg_refs:
        mid = str(ref.get("id") or "")
        if not mid:
            continue
        if mid in processed_set:
            emails_dup += 1
            continue
        try:
            full = svc.users().messages().get(userId="me", id=mid, format="full").execute()
            payload = full.get("payload") or {}
            headers = payload.get("headers") or []
            subject = _header_value(headers, "Subject")
            sender = _header_value(headers, "From")
            body = extract_email_body(payload)
            cands = extract_job_candidates_from_alert(body, subject=subject)
            emails_checked += 1
            for c in cands:
                u = str(c.get("url") or "").strip()
                if not u or u in seen_urls:
                    continue
                seen_urls.add(u)
                title = str(c.get("title") or "").strip()
                company = str(c.get("company_name") or "Unknown Company").strip()
                loc = str(c.get("location") or "").strip()
                yoe_hint = str(c.get("yoe_hint") or "").strip()
                snippet = str(c.get("snippet") or "").strip()
                ats = str(c.get("ats_type") or "custom")
                jd_stub = " ".join(
                    p for p in (
                        f"Gmail alert ({sender} · {subject[:100]}).",
                        f"Experience: {yoe_hint}." if yoe_hint else "",
                        snippet,
                    ) if p
                ).strip()
                if not title or title.startswith("Job Posting ("):
                    collector.add("missing_fields", company_name=company, url=u, title_raw=title, location_raw=loc)
                    continue
                if loc:
                    loc_ok, loc_conf = evaluate_location_match(loc, f"{subject} {snippet}", cfg=pcfg)
                    if not loc_ok:
                        collector.add("not_blr", company_name=company, url=u, title_raw=title, location_raw=loc)
                        continue
                else:
                    loc_conf = ""
                if not matches_eng_title(title, cfg=pcfg):
                    collector.add("title_miss", company_name=company, url=u, title_raw=title, location_raw=loc)
                    continue
                if not is_go_role(title, jd_stub, cfg=pcfg):
                    bad_t, _bad_msg, bad_code = hard_mismatch_code(title, jd_stub, cfg=pcfg)
                    if bad_t:
                        collector.add(bad_code or "hard_mismatch_title", company_name=company, url=u, title_raw=title, location_raw=loc)
                        continue
                kind = "direct_ats" if (ats in PUBLIC_SYNC_ATS or ats in {"workday", "icims"}) else "board"
                sub_src = str(c.get("sub_source") or "").strip().lower() or (
                    ats if ats in {"indeed", "linkedin", "naukri", "instahyre", "wellfound", "cutshort"} else None
                )
                comp_hint = str(c.get("comp_hint") or "").strip()
                postings.append(RawJobPosting(
                    source_name="gmail_alert",
                    sub_source=sub_src,
                    external_id=mid,
                    company_name=company,
                    title=title,
                    location=loc,
                    work_mode=infer_work_mode(loc, jd_stub),
                    apply_url=u,
                    source_url=u,
                    salary_text=comp_hint,
                    jd_raw=jd_stub,
                    ats_type=ats,
                    primary_apply_kind=kind,
                    location_confidence=loc_conf,
                ))
            processed_list.append(mid)
            processed_set.add(mid)
        except Exception as exc:
            logger.warning("Failed to parse Gmail message", extra={"source": "gmail_alert", "message_id": mid, "error": str(exc)})

    return {
        "label": use_label,
        "status": "ok",
        "error": None,
        "postings": postings,
        "emails_checked": emails_checked,
        "emails_skipped_dup": emails_dup,
        "processed_list": processed_list,
        "collector": collector,
        "duration_ms": int((time.monotonic() - t0) * 1000),
    }


def apply_gmail_alerts_batch(
    session: Session,
    batch: dict[str, Any],
    *,
    profile: Profile | None,
) -> dict[str, Any]:
    """Single serialized SQLite writer transaction for fetched Gmail alerts."""
    use_label = batch["label"]
    collector: RejectionCollector = batch["collector"]
    if batch.get("status") != "ok":
        msg = batch.get("error") or "Gmail sync error"
        set_setting(session, "gmail_last_error", msg[:400])
        record_sync_run(
            session,
            source_name="gmail_alert",
            company_name=f"label:{use_label}",
            status="error",
            duration_ms=int(batch.get("duration_ms") or 0),
            error=msg[:500],
            page_logs_json=collector.page_logs_json(),
        )
        return {
            "label": use_label,
            "emails_checked": 0,
            "emails_skipped_dup": 0,
            "fetched": 0,
            "added": 0,
            "merged": 0,
            "filtered_out": 0,
            "error": msg,
            "duration_ms": int(batch.get("duration_ms") or 0),
        }

    postings: list[RawJobPosting] = batch.get("postings") or []
    stats = ingest_postings(session, postings, profile=profile, source_label="gmail_alert", collector=collector)
    set_setting(session, "gmail_processed_ids", list(batch.get("processed_list") or [])[-MAX_PROCESSED_IDS:])
    set_setting(session, "gmail_last_sync_at", utcnow().isoformat())
    set_setting(session, "gmail_last_error", "")
    set_setting(session, "gmail_needs_reauth", False)
    record_sync_run(
        session,
        source_name="gmail_alert",
        company_name=f"label:{use_label} ({batch.get('emails_checked', 0)} emails)",
        status="ok",
        fetched=len(postings),
        added=stats["added"],
        merged=stats["merged"],
        filtered=stats["filtered_out"],
        duration_ms=int(batch.get("duration_ms") or 0),
        rejection_counts=collector.counts,
        rejection_samples=collector.samples,
        page_logs_json=collector.page_logs_json(),
    )
    return {
        "label": use_label,
        "emails_checked": batch.get("emails_checked", 0),
        "emails_skipped_dup": batch.get("emails_skipped_dup", 0),
        "fetched": len(postings),
        "added": stats["added"],
        "merged": stats["merged"],
        "filtered_out": stats["filtered_out"],
        "resolved": {},
        "error": None,
        "duration_ms": int(batch.get("duration_ms") or 0),
    }


def backfill_indeed_emails(
    session: Session,
    profile: Profile | None = None,
    *,
    days: int = 30,
    service_override: Any = None,
) -> dict[str, Any]:
    """Re-scan Indeed alert senders (last N days, default 30d), bypassing gmail_processed_ids for Indeed ONLY."""
    t0 = time.monotonic()
    pcfg = get_personal_config(session)
    use_days = max(1, min(90, int(days)))
    senders = [s.strip() for s in (pcfg.gmail_indeed_senders or ["alert@indeed.com", "donotreply@jobalert.indeed.com", "jobalert.indeed.com", "indeedemail.com"]) if s.strip()]
    ind_q = f"({' OR '.join(f'from:{s}' for s in senders)}) newer_than:{use_days}d"

    collector = RejectionCollector("gmail_alert", "indeed_backfill")
    try:
        if service_override is not None:
            svc = service_override
        else:
            if not _packages_available():
                raise RuntimeError("Google OAuth libraries missing in backend/.venv.")
            from googleapiclient.discovery import build

            creds = _load_credentials(session)
            svc = build("gmail", "v1", credentials=creds, cache_discovery=False)
        msg_refs = _list_all_message_refs(svc, ind_q, 100, collector=collector, label="indeed_backfill")
    except Exception as exc:
        msg = f"Indeed backfill error: {exc}"
        record_sync_run(session, source_name="gmail_alert", company_name="indeed_backfill", status="error", error=msg[:500], page_logs_json=collector.page_logs_json())
        return {"days": use_days, "emails_checked": 0, "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "error": msg}

    emails_checked = 0
    postings: list[RawJobPosting] = []
    seen_urls: set[str] = set()

    for ref in msg_refs:
        mid = str(ref.get("id") or "")
        if not mid:
            continue
        try:
            full = svc.users().messages().get(userId="me", id=mid, format="full").execute()
            payload = full.get("payload") or {}
            headers = payload.get("headers") or []
            subject = _header_value(headers, "Subject")
            sender = _header_value(headers, "From")
            body = extract_email_body(payload)
            cands = extract_job_candidates_from_alert(body, subject=subject)
            emails_checked += 1
            for c in cands:
                if (c.get("sub_source") or c.get("ats_type")) != "indeed":
                    continue
                u = str(c.get("url") or "").strip()
                if not u or u in seen_urls:
                    continue
                seen_urls.add(u)
                title = str(c.get("title") or "").strip()
                company = str(c.get("company_name") or "Unknown Company").strip()
                loc = str(c.get("location") or "").strip()
                snippet = str(c.get("snippet") or "").strip()
                comp_hint = str(c.get("comp_hint") or "").strip()
                jd_stub = " ".join(p for p in (f"Gmail alert ({sender} · {subject[:100]}).", snippet) if p).strip()
                if not title or title.startswith("Job Posting ("):
                    collector.add("missing_fields", company_name=company, url=u, title_raw=title, location_raw=loc)
                    continue
                if loc:
                    loc_ok, loc_conf = evaluate_location_match(loc, f"{subject} {snippet}", cfg=pcfg)
                    if not loc_ok:
                        collector.add("not_blr", company_name=company, url=u, title_raw=title, location_raw=loc)
                        continue
                else:
                    loc_conf = ""
                if not matches_eng_title(title, cfg=pcfg):
                    collector.add("title_miss", company_name=company, url=u, title_raw=title, location_raw=loc)
                    continue
                if not is_go_role(title, jd_stub, cfg=pcfg):
                    bad_t, _bad_msg, bad_code = hard_mismatch_code(title, jd_stub, cfg=pcfg)
                    if bad_t:
                        collector.add(bad_code or "hard_mismatch_title", company_name=company, url=u, title_raw=title, location_raw=loc)
                        continue
                postings.append(RawJobPosting(
                    source_name="gmail_alert",
                    sub_source="indeed",
                    external_id=mid,
                    company_name=company,
                    title=title,
                    location=loc,
                    work_mode=infer_work_mode(loc, jd_stub),
                    apply_url=u,
                    source_url=u,
                    salary_text=comp_hint,
                    jd_raw=jd_stub,
                    ats_type="indeed",
                    primary_apply_kind="board",
                    location_confidence=loc_conf,
                ))
        except Exception as exc:
            logger.warning("Failed to parse Indeed backfill message", extra={"source": "gmail_alert", "message_id": mid, "error": str(exc)})

    stats = ingest_postings(session, postings, profile=profile, source_label="gmail_alert", collector=collector)
    record_sync_run(
        session,
        source_name="gmail_alert",
        company_name=f"indeed_backfill ({use_days}d, {emails_checked} emails)",
        status="ok",
        fetched=len(postings),
        added=stats["added"],
        merged=stats["merged"],
        filtered=stats["filtered_out"],
        duration_ms=int((time.monotonic() - t0) * 1000),
        rejection_counts=collector.counts,
        rejection_samples=collector.samples,
        page_logs_json=collector.page_logs_json(),
    )
    return {
        "days": use_days,
        "emails_checked": emails_checked,
        "fetched": len(postings),
        "added": stats["added"],
        "merged": stats["merged"],
        "filtered_out": stats["filtered_out"],
        "error": None,
    }


if __name__ == "__main__":
    import argparse
    from sqlmodel import Session as _Session
    from ..database import engine, init_db

    parser = argparse.ArgumentParser(description="Read-only Gmail OAuth alert ingestion (.env client + auto-refresh token)")
    parser.add_argument("--auth", action="store_true", help="Run one-time browser OAuth consent")
    parser.add_argument("--sync", action="store_true", help="Sync alerts & resolve official portals")
    args = parser.parse_args()
    init_db()
    with _Session(engine) as _s:
        if args.auth:
            print(json.dumps(run_gmail_oauth_flow(_s), indent=2))
        if args.sync:
            prof = _s.get(Profile, 1)
            print(json.dumps(sync_gmail_alerts(_s, prof), indent=2))
        if not args.auth and not args.sync:
            print(json.dumps(get_gmail_status(_s), indent=2))
