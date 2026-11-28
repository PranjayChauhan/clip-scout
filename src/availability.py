"""Live availability verification for clipping campaigns (zero-token, deterministic HTTP checks)."""

from __future__ import annotations

import concurrent.futures
from typing import Iterable

import httpx

from src.adapters.base import DEFAULT_ADAPTER_HEADERS
from src.schema import Campaign, utc_now_iso

# Phrases (case-insensitive) that indicate a campaign page is closed/expired/gone.
CLOSED_SIGNALS: tuple[str, ...] = (
    "campaign closed",
    "campaign ended",
    "campaign expired",
    "no longer accepting",
    "no longer available",
    "submissions closed",
    "submissions are closed",
    "this campaign has ended",
    "campaign not found",
    "page not found",
    "404",
)

# HTTP status codes that definitively mean the campaign is unavailable.
_CLOSED_STATUS_CODES: frozenset[int] = frozenset({404, 410, 451})


def _classify_response(resp: httpx.Response) -> str:
    """Classify a single HTTP response as 'available', 'closed', or 'unknown'."""
    if resp.status_code in _CLOSED_STATUS_CODES:
        return "closed"
    if resp.status_code >= 400:
        # Other 4xx/5xx generally means the campaign is not reachable/usable.
        return "closed"
    text = (resp.text or "").lower()
    if any(signal in text for signal in CLOSED_SIGNALS):
        return "closed"
    # If the final URL changed to a generic not-found/error page, treat as closed.
    final_path = str(resp.url.path or "").lower()
    if "404" in final_path or "not-found" in final_path or "not_found" in final_path:
        return "closed"
    return "available"


def check_campaign_availability(campaign: Campaign, timeout_seconds: float = 10.0) -> str:
    """Perform a deterministic HTTP availability check for a single campaign URL.

    Returns one of: 'available', 'closed', 'unknown'.
    """
    url = (campaign.url or "").strip()
    if not url:
        return "unknown"
    try:
        with httpx.Client(
            headers=DEFAULT_ADAPTER_HEADERS, timeout=timeout_seconds, follow_redirects=True
        ) as client:
            resp = client.get(url)
        return _classify_response(resp)
    except httpx.TimeoutException:
        return "unknown"
    except httpx.HTTPError:
        return "unknown"
    except Exception:  # noqa: BLE001 - never crash availability checks
        return "unknown"


def verify_campaigns(
    campaigns: Iterable[Campaign],
    timeout_seconds: float = 10.0,
    max_workers: int = 8,
) -> list[Campaign]:
    """Verify availability for a collection of campaigns in parallel.

    Mutates each campaign's `availability_status` and `availability_checked_at`
    fields and returns the same list.
    """
    items = list(campaigns)
    if not items:
        return items

    def _worker(camp: Campaign) -> tuple[Campaign, str]:
        return camp, check_campaign_availability(camp, timeout_seconds=timeout_seconds)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, max_workers)) as executor:
        futures = {executor.submit(_worker, c): c for c in items}
        for future in concurrent.futures.as_completed(futures):
            camp, status = future.result()
            camp.availability_status = status  # type: ignore[assignment]
            camp.availability_checked_at = utc_now_iso()

    return items


__all__ = ["CLOSED_SIGNALS", "check_campaign_availability", "verify_campaigns"]