"""Transport and parsers for the public Zano chain-health feeds.

Transport rules (binding, from the spike report):
- Stdlib urllib only, through the VM proxy env that already exists.
  No wallet, no API key, no sign-in. Read-only.
- Timeout 60 seconds per attempt. Retry each feed up to 6 times with
  a backoff of 1.5 seconds, growing per attempt.
- A partial read (http.client.IncompleteRead, truncated body) is a
  FAILURE, never data. The partial body is discarded and never parsed,
  even when the field being sought sits before the cut point.
- HTTPError is recorded with its status plus the first 200 characters
  of the body. Only 429 and 5xx are retried; 400/404 fail at once.
- User-Agent carries the tool name and version only, no repo URL,
  because no repo exists yet.
- GitHub: /releases/latest ONLY. Never /tags (stale, no v2.2.3.x).
- docs.zano.org is NOT fetched at all in v0.1.0: urllib fails on it
  from this VM and the page is a JS shell with no version string.
  The one docs fact this tool states (the getinfo page does not
  document the `version` field) is spike-verified, not re-fetched.

Parsers fail loudly with the missing field names instead of returning
stale numbers. Fields that are always empty or unverified are never
read: block_tself_size / size (always "0"), transactions_volume_per_day
(always 0), the get_info `mi` field (meaning unverified), and the
docs version string "2.2.1.506" (browser-only, not re-verified).

Timestamps: get_info last_block_timestamp is the PoS-shifted
consensus timestamp (up to ~990 s ahead of real time: in the spike
it read 07:06:30Z for a block really produced at 06:50:00Z). The
blocks window carries actual (unshifted) timestamps, so the tip
block's window timestamp is used as the get_info source timestamp
for staleness. Alt ages always use actual_timestamp, never the
shifted timestamp.
"""

import datetime
import email.utils
import html
import http.client
import json
import re
import time
import urllib.error
import urllib.request

__all__ = [
    "ALT_URL",
    "BLOCKS_URL",
    "EXPLORER_HOME_URL",
    "GET_INFO_URL",
    "GITHUB_LATEST_URL",
    "POOL_URL",
    "USER_AGENT",
    "ATOMIC_PER_ZANO",
    "BLOCK_WINDOW_COUNT",
    "ALT_FETCH_COUNT",
    "FetchError",
    "collect_round",
    "html_to_text",
    "parse_alt_blocks",
    "parse_blocks_window",
    "parse_explorer_homepage",
    "parse_get_info",
    "parse_github_latest",
    "parse_http_date",
    "parse_iso",
    "parse_pool_txs",
    "request",
    "timestamp_to_iso",
    "utcnow_iso",
]

USER_AGENT = "zano-chain-health-monitor/0.1.0 (community monitoring tool)"
MAX_TRIES = 6
TIMEOUT = 60
BACKOFF_BASE = 1.5
ATOMIC_PER_ZANO = 1000000000000

EXPLORER_API = "https://explorer.zano.org/api"
GET_INFO_URL = EXPLORER_API + "/get_info/4294967295"
BLOCKS_URL = EXPLORER_API + "/get_blocks_details"
ALT_URL = EXPLORER_API + "/get_alt_blocks_details"
POOL_URL = EXPLORER_API + "/get_pool_txs_details"
EXPLORER_HOME_URL = "https://explorer.zano.org/"
GITHUB_LATEST_URL = "https://api.github.com/repos/hyle-team/zano/releases/latest"

BLOCK_WINDOW_COUNT = 120
ALT_FETCH_COUNT = 25


class FetchError(Exception):
    """A feed fetch failed after all retries (or at once, if fatal)."""

    def __init__(self, message, status=None, attempts=0):
        super(FetchError, self).__init__(message)
        self.status = status
        self.attempts = attempts


def utcnow_iso():
    """Current UTC time as an ISO-8601 string with a Z suffix."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def timestamp_to_iso(value):
    """Unix timestamp (int or numeric string) to an ISO string in UTC."""
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return None
    return datetime.datetime.fromtimestamp(
        seconds, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso_to_dt(value):
    """Parse an ISO-8601 string to an aware UTC datetime, or None."""
    if not value:
        return None
    try:
        dt = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def parse_iso(value):
    """Parse an ISO-8601 timestamp to an ISO string in UTC, or None."""
    dt = _parse_iso_to_dt(value)
    if dt is None:
        return None
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_http_date(value):
    """Parse an HTTP Date header to an ISO string in UTC, or None."""
    if not value:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def request(url, data=None, timeout=TIMEOUT, tries=MAX_TRIES, sleep_fn=time.sleep):
    """Fetch one URL with retries.

    Returns (status, body_bytes, http_date, attempts, headers_dict).
    headers_dict holds the response headers with lower-cased keys.

    Raises:
        FetchError: If every attempt fails, or on a non-retryable HTTP
            status. A partial read raises FetchError too; the partial
            body is never returned, so no caller can parse it.
    """
    body = json.dumps(data).encode("utf-8") if data is not None else None
    if body is not None:
        headers = {"User-Agent": USER_AGENT, "Content-Type": "application/json",
                   "Accept": "application/json"}
    else:
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    last_err = ""
    for attempt in range(1, tries + 1):
        req = urllib.request.Request(url, data=body, headers=headers,
                                     method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                hdrs = {k.lower(): v for k, v in resp.headers.items()}
                return resp.status, raw, resp.headers.get("Date"), attempt, hdrs
        except http.client.IncompleteRead as exc:
            last_err = "IncompleteRead: %d bytes received, body truncated" % len(exc.partial)
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read().decode("utf-8", "replace")[:200]
            except Exception:
                detail = ""
            message = "HTTPError %s: %s" % (exc.code, detail)
            if exc.code == 429 or exc.code >= 500:
                last_err = message
            else:
                raise FetchError(message, status=exc.code, attempts=attempt)
        except Exception as exc:  # noqa: BLE001 - record and retry
            last_err = "%s: %s" % (type(exc).__name__, exc)
        if attempt < tries:
            sleep_fn(BACKOFF_BASE * attempt)
    raise FetchError("fetch failed after %d tries: %s" % (tries, last_err), attempts=tries)


def _request_json(request_fn, url, data=None):
    """Fetch and JSON-decode one endpoint.

    Returns (payload, status, http_date, attempts, headers_dict).
    """
    status, raw, http_date, attempts, hdrs = request_fn(url, data)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise FetchError("invalid JSON from %s: %s" % (url, exc), status=status, attempts=attempts)
    return payload, status, http_date, attempts, hdrs


def _request_text(request_fn, url):
    """Fetch one page as text.

    Returns (text, status, http_date, attempts, headers_dict).
    """
    status, raw, http_date, attempts, hdrs = request_fn(url)
    return raw.decode("utf-8", "replace"), status, http_date, attempts, hdrs


def html_to_text(page):
    """Strip HTML to plain text, keeping labelled numbers next to labels."""
    page = re.sub(r"(?i)<(br|/p|/div|/li|/tr|/h\d)[^>]*>", "\n", page)
    page = re.sub(r"(?i)<script[^>]*>.*?</script>", " ", page, flags=re.S)
    page = re.sub(r"(?i)<style[^>]*>.*?</style>", " ", page, flags=re.S)
    page = re.sub(r"<[^>]+>", " ", page)
    page = html.unescape(page)
    page = re.sub(r"[ \t]+", " ", page)
    page = re.sub(r"\n\s*\n+", "\n", page)
    return page


# ---------------------------------------------------------------------------
# Explorer get_info (JSON-RPC wrapper, /4294967295 flags required)
# ---------------------------------------------------------------------------

_GET_INFO_REQUIRED = (
    "height", "last_block_hash", "last_block_timestamp",
    "last_pos_timestamp", "last_pow_timestamp", "alt_blocks_count",
    "current_network_hashrate_350", "version", "is_hardfok_active",
    "seconds_for_10_blocks", "seconds_for_30_blocks",
    "transactions_cnt_per_day", "tx_pool_size", "total_coins",
    "tx_count", "pos_block_ts_shift_vs_actual",
)


def parse_get_info(payload):
    """Parse the get_info JSON-RPC payload.

    Returns a dict with the fields the monitor uses. total_coins is
    returned in ZANO (the raw value is a string of atomic units).
    The `mi` field is deliberately never read: its meaning is
    unverified. transactions_volume_per_day is never read either:
    it is always 0 because amounts are hidden.

    The /4294967295 form returns the fields under "result". The bare
    form returns the same fields unwrapped at the top level, and it is
    degraded (last_pos_timestamp and last_pow_timestamp are 0,
    current_network_hashrate_50 is 0), which is why the /4294967295
    form is mandatory. Both shapes are accepted; the degraded values
    are passed through so calibration fails loudly instead of being
    silently patched.
    """
    if not isinstance(payload, dict):
        raise ValueError("get_info payload is not an object")
    result = payload.get("result", payload)
    if not isinstance(result, dict):
        raise ValueError("get_info result is not an object")
    missing = [k for k in _GET_INFO_REQUIRED if k not in result]
    if missing:
        raise ValueError("get_info fields missing: " + ", ".join(missing))
    try:
        total_coins_zano = int(result["total_coins"]) / ATOMIC_PER_ZANO
    except (TypeError, ValueError) as exc:
        raise ValueError("get_info total_coins not numeric: %s" % exc)
    hf_active = result["is_hardfok_active"]
    if not isinstance(hf_active, list) or not all(isinstance(x, bool) for x in hf_active):
        raise ValueError("get_info is_hardfok_active is not a list of booleans")
    return {
        "height": int(result["height"]),
        "last_block_hash": str(result["last_block_hash"]),
        "last_block_timestamp": int(result["last_block_timestamp"]),
        "last_pos_timestamp": int(result["last_pos_timestamp"]),
        "last_pow_timestamp": int(result["last_pow_timestamp"]),
        "alt_blocks_count": int(result["alt_blocks_count"]),
        "hashrate_ghs": float(result["current_network_hashrate_350"]) / 1000000000.0,
        "version": str(result["version"]),
        "is_hardfok_active": hf_active,
        "seconds_for_10_blocks": int(result["seconds_for_10_blocks"]),
        "seconds_for_30_blocks": int(result["seconds_for_30_blocks"]),
        "transactions_cnt_per_day": int(result["transactions_cnt_per_day"]),
        "tx_pool_size": int(result["tx_pool_size"]),
        "total_coins_zano": total_coins_zano,
        "tx_count": int(result["tx_count"]),
        "pos_block_ts_shift_vs_actual": int(result["pos_block_ts_shift_vs_actual"]),
    }


# ---------------------------------------------------------------------------
# Explorer get_blocks_details (plain list; offset 0 = oldest block)
# ---------------------------------------------------------------------------

def parse_blocks_window(payload, expected_tip_height, expected_count):
    """Parse a get_blocks_details window and verify it covers the tip.

    Each block keeps only height, timestamp (int, actual timestamp),
    type ("0"/"1"), tr_count, and total_fee. object_in_json, blob,
    prev_id and block_tself_size are dropped: the size field is
    always "0" and the JSON blob is ~9 KB per block.

    Raises:
        ValueError: If the window is short, or its max height is not
            the expected tip height, or a block lacks a needed field.
    """
    if not isinstance(payload, list):
        raise ValueError("blocks payload is not a list")
    if len(payload) != expected_count:
        raise ValueError("blocks window has %d rows, expected %d"
                         % (len(payload), expected_count))
    blocks = []
    for item in payload:
        try:
            blocks.append({
                "height": int(item["height"]),
                "timestamp": int(item["timestamp"]),
                "type": str(item["type"]),
                "tr_count": int(item["tr_count"]),
                "total_fee": int(item["total_fee"]),
            })
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("block entry missing fields: %s" % exc)
    heights = [b["height"] for b in blocks]
    if max(heights) != expected_tip_height:
        raise ValueError("blocks window max height %d, expected tip %d"
                         % (max(heights), expected_tip_height))
    if min(heights) != expected_tip_height - expected_count + 1:
        raise ValueError("blocks window min height %d, expected %d"
                         % (min(heights), expected_tip_height - expected_count + 1))
    if sorted(heights) != list(range(expected_tip_height - expected_count + 1,
                                     expected_tip_height + 1)):
        raise ValueError("blocks window heights are not contiguous")
    return blocks


# ---------------------------------------------------------------------------
# Explorer get_alt_blocks_details (plain list; offset 0 = newest alt)
# ---------------------------------------------------------------------------

def parse_alt_blocks(payload):
    """Parse an alt-blocks list, newest first.

    Each alt keeps only height, timestamp, actual_timestamp, type
    (int 0/1), and is_orphan. transactions_details, size (always "0"),
    difficulty and the rest are dropped. Age is always computed from
    actual_timestamp, never from timestamp: PoS alts carry a shifted
    timestamp (up to ~990 s).
    """
    if not isinstance(payload, list):
        raise ValueError("alt blocks payload is not a list")
    alts = []
    for item in payload:
        try:
            alts.append({
                "height": int(item["height"]),
                "timestamp": int(item["timestamp"]),
                "actual_timestamp": int(item["actual_timestamp"]),
                "type": int(item["type"]),
                "is_orphan": bool(item["is_orphan"]),
            })
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("alt block entry missing fields: %s" % exc)
    return alts


# ---------------------------------------------------------------------------
# Explorer get_pool_txs_details ({"result": {"status": "OK", "txs": [...]}})
# ---------------------------------------------------------------------------

def parse_pool_txs(payload):
    """Parse the mempool transaction list.

    Each tx keeps id, fee (atomic int), blob_size, and timestamp
    (unix int). An empty pool is a valid empty list, not an error.
    """
    try:
        result = payload["result"]
    except (KeyError, TypeError) as exc:
        raise ValueError("pool payload missing result: %s" % exc)
    if result.get("status") != "OK":
        raise ValueError("pool result status is %r, expected OK" % result.get("status"))
    # An empty pool is a valid empty list, not an error: the API
    # returns {"result": {"status": "OK"}} with no txs key at all
    # (verified live 2026-12-07 when tx_pool_size was 0).
    txs = result.get("txs") or []
    if not isinstance(txs, list):
        raise ValueError("pool txs is not a list")
    out = []
    for item in txs:
        try:
            out.append({
                "id": str(item["id"]),
                "fee": int(item["fee"]),
                "blob_size": int(item["blob_size"]),
                "timestamp": int(item["timestamp"]),
            })
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("pool tx entry missing fields: %s" % exc)
    return out


# ---------------------------------------------------------------------------
# GitHub /releases/latest ONLY (never /tags)
# ---------------------------------------------------------------------------

def parse_github_latest(payload, headers):
    """Parse the latest release payload plus the rate-limit header.

    Returns tag_name, published_at (ISO), prerelease, body, and the
    remaining unauthenticated rate limit (int or None). hf8_mentioned
    is True when the release name or body mentions HF8 or an
    activation height.
    """
    try:
        tag = str(payload["tag_name"])
        published = parse_iso(payload["published_at"])
        prerelease = bool(payload["prerelease"])
        body = str(payload.get("body") or "")
        name = str(payload.get("name") or "")
    except (KeyError, TypeError) as exc:
        raise ValueError("github latest payload missing fields: %s" % exc)
    if published is None:
        raise ValueError("github latest published_at is not ISO")
    remaining = None
    raw_remaining = headers.get("x-ratelimit-remaining") if headers else None
    if raw_remaining is not None:
        try:
            remaining = int(raw_remaining)
        except (TypeError, ValueError):
            remaining = None
    haystack = (name + "\n" + body).lower()
    return {
        "tag_name": tag,
        "published_at": published,
        "prerelease": prerelease,
        "body": body,
        "rate_limit_remaining": remaining,
        "hf8_mentioned": ("hf8" in haystack or "activation height" in haystack),
    }


# ---------------------------------------------------------------------------
# Explorer homepage (HTML): staking cards + Transactions card (est only)
# ---------------------------------------------------------------------------

def parse_explorer_homepage(text):
    """Parse the staking and Transactions cards from the homepage text.

    Numbers use spaces as thousand separators ("11 335 714.24").
    All three values are labelled (est) in the output: the cards
    carry no timestamp, so they are never presented as live-timestamped
    data. Raises ValueError when a card is missing.
    """
    flat = re.sub(r"\s+", " ", text)
    out = {}

    m = re.search(r"Staked Coins \(est\)\s+([0-9][0-9 ]*\.[0-9]{2})\s*ZANO", flat)
    if not m:
        raise ValueError("homepage missing Staked Coins (est) card")
    out["staked_zano_est"] = float(m.group(1).replace(" ", ""))

    m = re.search(r"Staked Coins \(est\).{0,200}?([0-9]+(?:\.[0-9]+)?)%\s*from total supply", flat)
    if not m:
        raise ValueError("homepage missing staked percentage")
    out["staked_pct_est"] = float(m.group(1))

    m = re.search(r"Real Time APY\s+([0-9]+(?:\.[0-9]+)?)%", flat)
    if not m:
        raise ValueError("homepage missing Real Time APY card")
    out["apy_est_pct"] = float(m.group(1))

    m = re.search(r"Transactions\s+([0-9][0-9 ]*)", flat)
    if not m:
        raise ValueError("homepage missing Transactions card")
    out["homepage_tx_count"] = int(m.group(1).replace(" ", ""))
    return out


# ---------------------------------------------------------------------------
# One polling round over every feed
# ---------------------------------------------------------------------------

def _ok(request_fn, url, data, parser, label):
    """Fetch one feed and parse it. Returns a feed record dict."""
    try:
        if data is None and parser is parse_explorer_homepage:
            text, status, http_date, attempts, _hdrs = _request_text(request_fn, url)
            parsed = parser(html_to_text(text))
        elif data is None:
            payload, status, http_date, attempts, hdrs = _request_json(request_fn, url)
            parsed = parser(payload, hdrs) if parser is parse_github_latest else parser(payload)
        else:
            payload, status, http_date, attempts, hdrs = _request_json(request_fn, url, data)
            parsed = parser(payload)
    except (FetchError, ValueError, http.client.IncompleteRead) as exc:
        status = getattr(exc, "status", None)
        return {"status": "error", "error": str(exc), "http_status": status,
                "attempts": getattr(exc, "attempts", 0)}
    return {"status": "ok", "http_status": status, "attempts": attempts,
            "http_date": http_date, "parsed": parsed}


def collect_round(request_fn=None, fetched_utc=None):
    """Poll every feed once and return the raw round dict.

    One dead feed never stops the round: each feed is caught on its
    own and recorded with status "error". The blocks and alt feeds
    depend on get_info for the tip height; when get_info is dead
    they are recorded as errors with that reason, and the GitHub and
    homepage feeds still run.

    Args:
        request_fn: Callable like request(url, data=None). Defaults to
            the real transport. Tests inject a fake here.
        fetched_utc: ISO timestamp for the round; defaults to now.
    """
    if request_fn is None:
        request_fn = request
    if fetched_utc is None:
        fetched_utc = utcnow_iso()
    feeds = {}

    feeds["get_info"] = _ok(request_fn, GET_INFO_URL, None, parse_get_info, "get_info")
    if feeds["get_info"]["status"] == "ok":
        # Provisional: the raw last_block_timestamp. It is replaced
        # below with the tip block actual timestamp once the blocks
        # window is fetched, because last_block_timestamp is the
        # PoS-shifted consensus timestamp (up to ~990 s ahead of real
        # time). When the blocks feed is dead the shifted value stays,
        # flagged by source_timestamp_basis.
        feeds["get_info"]["source_timestamp"] = timestamp_to_iso(
            feeds["get_info"]["parsed"]["last_block_timestamp"])
        feeds["get_info"]["source_timestamp_basis"] = (
            "last_block_timestamp (may be PoS-shifted)")
    else:
        feeds["get_info"]["source_timestamp"] = None

    tip_height = None
    if feeds["get_info"]["status"] == "ok":
        tip_height = feeds["get_info"]["parsed"]["height"] - 1
        offset = tip_height - BLOCK_WINDOW_COUNT + 1
        blocks_url = "%s/%d/%d" % (BLOCKS_URL, offset, BLOCK_WINDOW_COUNT)
        record = _ok(request_fn, blocks_url, None,
                     lambda p: parse_blocks_window(p, tip_height, BLOCK_WINDOW_COUNT),
                     "blocks")
        feeds["blocks"] = record
        if record["status"] == "ok":
            newest_ts = max(b["timestamp"] for b in record["parsed"])
            record["source_timestamp"] = timestamp_to_iso(newest_ts)
            # The get_info last_block_timestamp is the PoS-shifted
            # consensus timestamp: in the spike it read 07:06:30Z while
            # the block was really produced at 06:50:00Z, 991 s earlier.
            # The blocks window carries actual (unshifted) timestamps,
            # so the tip block's window timestamp is the true source
            # time for get_info staleness. Without a blocks window the
            # shifted value is used and flagged as such.
            tip = max(record["parsed"], key=lambda b: b["height"])
            feeds["get_info"]["source_timestamp"] = timestamp_to_iso(tip["timestamp"])
            feeds["get_info"]["source_timestamp_basis"] = (
                "tip block actual timestamp from blocks window")
        else:
            record["source_timestamp"] = None
    else:
        feeds["blocks"] = {"status": "error",
                           "error": "get_info dead: tip height unknown",
                           "http_status": None, "attempts": 0,
                           "source_timestamp": None}

    if feeds["get_info"]["status"] == "ok":
        alt_url = "%s/0/%d" % (ALT_URL, ALT_FETCH_COUNT)
        record = _ok(request_fn, alt_url, None, parse_alt_blocks, "alt")
        feeds["alt"] = record
        if record["status"] == "ok" and record["parsed"]:
            newest_actual = max(a["actual_timestamp"] for a in record["parsed"])
            record["source_timestamp"] = timestamp_to_iso(newest_actual)
        else:
            record["source_timestamp"] = None
    else:
        feeds["alt"] = {"status": "error",
                        "error": "get_info dead: alt fetch skipped",
                        "http_status": None, "attempts": 0,
                        "source_timestamp": None}

    feeds["pool"] = _ok(request_fn, POOL_URL, None, parse_pool_txs, "pool")
    if feeds["pool"]["status"] == "ok":
        txs = feeds["pool"]["parsed"]
        if txs:
            newest_ts = max(t["timestamp"] for t in txs)
            feeds["pool"]["source_timestamp"] = timestamp_to_iso(newest_ts)
        else:
            feeds["pool"]["source_timestamp"] = None

    feeds["github"] = _ok(request_fn, GITHUB_LATEST_URL, None,
                          parse_github_latest, "github")
    if feeds["github"]["status"] == "ok":
        # The source time of the GitHub feed is when it was fetched,
        # not the release publish date: a release published weeks ago
        # is current data, not stale data. published_at stays in the
        # parsed record and is shown in the readiness panel.
        feeds["github"]["source_timestamp"] = fetched_utc

    feeds["homepage"] = _ok(request_fn, EXPLORER_HOME_URL, None,
                            parse_explorer_homepage, "homepage")
    if feeds["homepage"]["status"] == "ok":
        # The cards carry no timestamp: staleness can only be measured
        # from the monitor's own fetch time, so the source timestamp
        # is None and the age is 0 at fetch time.
        feeds["homepage"]["source_timestamp"] = None

    return {"fetched_utc": fetched_utc, "feeds": feeds}
