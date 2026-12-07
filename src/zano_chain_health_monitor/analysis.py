"""Chain-health math: calibration, window stats, fork, mempool, readiness.

DEFINITIONS (explicit):
- Block type calibration: "0" = PoS, "1" = PoW. The mapping is
  re-verified every run, never assumed from a previous run. Two
  anchors from get_info: the block at last_pow_timestamp must have
  type "1" (PoW timestamps are unshifted), and the block at
  last_pos_timestamp minus the PoS timestamp shift must have type
  "0". The tip block must match whichever of PoS/PoW produced the
  last block. When any anchor fails, the split is UNKNOWN.
- Block window: the newest 120 blocks. Block rate = count / span in
  minutes, where span uses the window timestamps (actual timestamps,
  unshifted). Empty block = tr_count == 1 (miner tx only). User tx
  per block = (sum of tr_count - block count) / block count.
- Alt rate: the newest 25 alts, span from min to max actual_timestamp
  (never from timestamp: PoS alts carry a shifted timestamp of up to
  ~990 s). Fork share = alt count / (alt count + main blocks produced
  in the same span), where main blocks = span minutes x block rate
  from the same round. Lag = get_info height - newest alt height.
- Mempool: depth, oldest tx age, fees in ZANO. One sample never
  proves "stuck": the monitor reports depth and oldest age only.
- Fork readiness: explorer daemon version (get_info `version`, bracket
  suffix stripped) vs the GitHub latest tag. is_hardfok_active is read
  as "#0 stub + HF1-HF7" while it has 8 entries; HF8 exists only when
  a 9th entry appears. HF8 status is "upcoming, activation height not
  announced (by design, hard-fork booster)" until then.
- STALE: age = fetched_utc - source timestamp. Age over 1 hour
  (3600 seconds) is STALE. Feeds with no source timestamp (pool when
  empty, homepage cards) have age 0 at fetch time and cannot go stale
  by age; a failed fetch there means dead, not stale.
- Staking is (est) only, never live: the homepage cards carry no
  timestamp. The panel is shown only when the values pass plausibility
  bounds (0 < staked < total coins, 0 < pct < 100, 0 < APY < 20) and,
  when a previous round exists, the staked estimate did not jump more
  than 2% between rounds; otherwise it is flagged unstable.
"""

import datetime
import re

__all__ = [
    "ATOMIC_PER_ZANO",
    "STALE_AFTER_SECONDS",
    "STAKING_JUMP_PCT",
    "age_seconds",
    "alt_stats",
    "block_window_stats",
    "calibrate_types",
    "compare_versions",
    "evaluate_alerts",
    "is_stale",
    "mempool_stats",
    "parse_daemon_version",
    "parse_timestamp",
    "readiness_section",
    "staking_check",
]

STALE_AFTER_SECONDS = 3600
STAKING_JUMP_PCT = 2.0
ATOMIC_PER_ZANO = 1000000000000


def parse_timestamp(value):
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


def age_seconds(source_timestamp, fetched_dt):
    """Age of a value in seconds; 0 when there is no source timestamp."""
    source_dt = parse_timestamp(source_timestamp)
    if source_dt is None:
        return 0.0
    return (fetched_dt - source_dt).total_seconds()


def is_stale(source_timestamp, fetched_dt):
    """True when the source timestamp is more than 1 hour old."""
    return age_seconds(source_timestamp, fetched_dt) > STALE_AFTER_SECONDS


def calibrate_types(blocks, last_pos_ts, last_pow_ts, last_block_ts, ts_shift):
    """Re-verify the "0" = PoS, "1" = PoW mapping for this run.

    Returns True only when every anchor holds:
    - the tip block (max height) matches whichever of PoS/PoW made
      the last block, with its window timestamp consistent with the
      PoS shift when the tip is PoS;
    - some block at last_pow_timestamp has type "1";
    - some block at last_pos_timestamp minus the shift has type "0".
    Any missing anchor or mismatch means UNKNOWN, never a guess.

    Anchors are matched by timestamp with "any block at that timestamp
    has the expected type", not by first block: two blocks can share
    one second. Round 4 (7 Des 2026) proved it: timestamp 1796627686
    held both the PoW tip (height 3935879, type "1") and a PoS block
    (height 3935878, type "0"); first-block lookup picked the PoS one
    and wrongly failed the PoW anchor.
    """
    if not blocks:
        return False
    by_ts = {}
    for block in blocks:
        by_ts.setdefault(block["timestamp"], []).append(block)
    tip = max(blocks, key=lambda b: b["height"])
    if last_pos_ts == last_block_ts:
        if tip["type"] != "0":
            return False
        if tip["timestamp"] != last_block_ts - ts_shift:
            return False
    elif last_pow_ts == last_block_ts:
        if tip["type"] != "1":
            return False
        if tip["timestamp"] != last_block_ts:
            return False
    else:
        return False
    pow_blocks = by_ts.get(last_pow_ts, [])
    if not any(b["type"] == "1" for b in pow_blocks):
        return False
    pos_blocks = by_ts.get(last_pos_ts - ts_shift, [])
    if not any(b["type"] == "0" for b in pos_blocks):
        return False
    return True


def block_window_stats(blocks, calibrated):
    """Statistics over the newest-blocks window.

    Returns count, span in minutes, blocks per minute, PoW/PoS counts
    (None when not calibrated), empty-block count and share, user tx
    per block, and total fees in ZANO. Block size is never reported:
    block_tself_size is always "0".
    """
    count = len(blocks)
    timestamps = [b["timestamp"] for b in blocks]
    span_minutes = (max(timestamps) - min(timestamps)) / 60.0 if count > 1 else 0.0
    rate = count / span_minutes if span_minutes > 0 else None
    tr_sum = sum(b["tr_count"] for b in blocks)
    empty = sum(1 for b in blocks if b["tr_count"] == 1)
    fee_zano = sum(b["total_fee"] for b in blocks) / ATOMIC_PER_ZANO
    out = {
        "count": count,
        "span_minutes": span_minutes,
        "blocks_per_min": rate,
        "empty_count": empty,
        "empty_pct": empty / count * 100.0 if count else None,
        "user_tx_per_block": (tr_sum - count) / count if count else None,
        "total_fee_zano": fee_zano,
    }
    if calibrated:
        pow_count = sum(1 for b in blocks if b["type"] == "1")
        pos_count = sum(1 for b in blocks if b["type"] == "0")
        out["pow_count"] = pow_count
        out["pos_count"] = pos_count
        out["pow_pct"] = pow_count / count * 100.0 if count else None
        out["pos_pct"] = pos_count / count * 100.0 if count else None
    else:
        out["pow_count"] = None
        out["pos_count"] = None
        out["pow_pct"] = None
        out["pos_pct"] = None
    return out


def alt_stats(alts, block_rate_per_min, get_info_height, fetched_dt):
    """Alt-block / fork statistics from the newest alts.

    Returns the fetched count, newest alt height and age (from
    actual_timestamp), lag behind the reported height, span in hours,
    alt rate per hour, main blocks produced in the same span, fork
    share in percent, and the PoS share of alts. Reorg depth is never
    computed: alt blocks carry no prev_id.
    """
    count = len(alts)
    if count == 0:
        return {"count": 0, "newest_alt_height": None, "lag_blocks": None,
                "span_hours": None, "alt_rate_per_hour": None,
                "main_blocks_in_span": None, "fork_share_pct": None,
                "alt_pos_share_pct": None, "newest_alt_age_seconds": None}
    newest = max(alts, key=lambda a: (a["height"], a["actual_timestamp"]))
    actuals = [a["actual_timestamp"] for a in alts]
    span_hours = (max(actuals) - min(actuals)) / 3600.0
    rate = count / span_hours if span_hours > 0 else None
    main_blocks = None
    fork_share = None
    if rate is not None and block_rate_per_min:
        main_blocks = span_hours * 60.0 * block_rate_per_min
        fork_share = count / (count + main_blocks) * 100.0
    newest_dt = datetime.datetime.fromtimestamp(
        newest["actual_timestamp"], tz=datetime.timezone.utc)
    return {
        "count": count,
        "newest_alt_height": newest["height"],
        "lag_blocks": get_info_height - newest["height"],
        "span_hours": span_hours,
        "alt_rate_per_hour": rate,
        "main_blocks_in_span": main_blocks,
        "fork_share_pct": fork_share,
        "alt_pos_share_pct": (sum(1 for a in alts if a["type"] == 0)
                              / count * 100.0),
        "newest_alt_age_seconds": (fetched_dt - newest_dt).total_seconds(),
    }


def mempool_stats(txs, fetched_dt):
    """Mempool depth, oldest tx age, and fees in ZANO."""
    if not txs:
        return {"depth": 0, "oldest_age_seconds": None,
                "newest_age_seconds": None, "fees_zano": [],
                "min_fee_zano": None, "max_fee_zano": None}
    fees = [t["fee"] / ATOMIC_PER_ZANO for t in txs]
    ages = []
    for tx in txs:
        tx_dt = datetime.datetime.fromtimestamp(
            tx["timestamp"], tz=datetime.timezone.utc)
        ages.append((fetched_dt - tx_dt).total_seconds())
    return {
        "depth": len(txs),
        "oldest_age_seconds": max(ages),
        "newest_age_seconds": min(ages),
        "fees_zano": fees,
        "min_fee_zano": min(fees),
        "max_fee_zano": max(fees),
    }


def parse_daemon_version(version_str):
    """Strip the bracket suffix from a daemon version string.

    "2.2.3.600[e53cc8b]" becomes "2.2.3.600". A plain version passes
    through unchanged.
    """
    return re.sub(r"\[.*\]$", "", version_str.strip())


def _version_parts(version_str):
    """Parse a dotted version into ints, or None when not numeric."""
    try:
        return [int(p) for p in version_str.split(".")]
    except ValueError:
        return None


def compare_versions(explorer_version, latest_tag):
    """Compare the explorer daemon version with the latest release tag.

    Returns (status, builds_behind): "current" with 0 when equal,
    "behind" with the patch difference when the first three components
    match, "ahead" with a negative difference, and "different line"
    with None when the release lines differ or a version is not numeric.
    """
    exp = _version_parts(explorer_version)
    lat = _version_parts(latest_tag)
    if exp is None or lat is None:
        return "different line", None
    if exp == lat:
        return "current", 0
    if len(exp) >= 4 and len(lat) >= 4 and exp[:3] == lat[:3]:
        return "behind" if lat[3] > exp[3] else "ahead", lat[3] - exp[3]
    if exp[:3] == lat[:3] and len(exp) == 3 and len(lat) == 3:
        return "different line", None
    return "different line", None


def readiness_section(get_info_parsed, github_parsed):
    """Fork-readiness facts from get_info and the latest release."""
    explorer_version = parse_daemon_version(get_info_parsed["version"])
    latest_tag = github_parsed["tag_name"]
    status, behind = compare_versions(explorer_version, latest_tag)
    hf_array = get_info_parsed["is_hardfok_active"]
    hf8_in_array = len(hf_array) >= 9
    if hf8_in_array:
        hf8_status = ("defined in daemon (array entry 9, active=%s)"
                      % hf_array[8])
    else:
        hf8_status = ("upcoming - activation height not announced "
                      "(by design, hard-fork booster)")
    return {
        "explorer_daemon_version": explorer_version,
        "latest_release": latest_tag,
        "latest_published_at": github_parsed["published_at"],
        "latest_prerelease": github_parsed["prerelease"],
        "version_status": status,
        "builds_behind": behind,
        "github_rate_limit_remaining": github_parsed["rate_limit_remaining"],
        "hf_array_len": len(hf_array),
        "hf_active_count": sum(1 for x in hf_array if x),
        "hf8_in_array": hf8_in_array,
        "hf8_status": hf8_status,
        "hf8_mentioned_in_latest_release": github_parsed["hf8_mentioned"],
    }


def staking_check(homepage_parsed, total_coins_zano, previous_staking):
    """Validate the homepage staking cards (est only, never live).

    Returns a staking record with status "est" when the values pass
    plausibility bounds and, when a previous round exists, the staked
    estimate did not jump more than 2% between rounds. Otherwise the
    status is "unstable" (bounds or jump failed) and the values are
    shown with that flag, never as live data.
    """
    staked = homepage_parsed["staked_zano_est"]
    pct = homepage_parsed["staked_pct_est"]
    apy = homepage_parsed["apy_est_pct"]
    problems = []
    if not (0 < staked):
        problems.append("staked estimate is not positive")
    if total_coins_zano is not None and staked >= total_coins_zano:
        problems.append("staked estimate exceeds total coins")
    if not (0 < pct < 100):
        problems.append("staked percentage outside 0-100")
    if not (0 < apy < 20):
        problems.append("APY outside 0-20")
    jump_pct = None
    if previous_staking is not None:
        prev = previous_staking.get("staked_zano_est")
        if prev:
            jump_pct = (staked - prev) / prev * 100.0
            if abs(jump_pct) > STAKING_JUMP_PCT:
                problems.append("staked estimate jumped %.2f%% since last round"
                                % jump_pct)
    return {
        "status": "est" if not problems else "unstable",
        "staked_zano_est": staked,
        "staked_pct_est": pct,
        "apy_est_pct": apy,
        "homepage_tx_count": homepage_parsed["homepage_tx_count"],
        "jump_pct": jump_pct,
        "problems": problems,
    }


def evaluate_alerts(record, previous_record=None):
    """Evaluate alert rules for a built round record.

    Alerts: a feed value STALE over 1 hour; the explorer daemon
    behind the latest release; HF8 newly mentioned in the latest
    release notes (change vs the previous round only); HF8 entering
    the is_hardfok_active array (change only). Fork share, mempool
    age, and staking (est) never trigger alerts on their own.
    """
    alerts = []
    for name, feed in sorted(record["feeds"].items()):
        if feed.get("status") != "ok":
            continue
        source_ts = feed.get("source_timestamp")
        if source_ts is None:
            continue
        fetched_dt = parse_timestamp(record["fetched_utc"])
        if is_stale(source_ts, fetched_dt):
            alerts.append(("ALERT", "feed value STALE over 1 hour: %s (age %.0f s, source %s)"
                           % (name, age_seconds(source_ts, fetched_dt), source_ts)))
    readiness = record.get("readiness")
    if readiness is not None and readiness["version_status"] == "behind":
        alerts.append(("ALERT", "readiness: explorer daemon %s is %d builds behind latest %s"
                       % (readiness["explorer_daemon_version"],
                          readiness["builds_behind"],
                          readiness["latest_release"])))
    if previous_record is not None and readiness is not None:
        prev_ready = previous_record.get("readiness")
        if prev_ready is not None:
            if (readiness["hf8_mentioned_in_latest_release"]
                    and not prev_ready["hf8_mentioned_in_latest_release"]):
                alerts.append(("ALERT", "HF8 newly mentioned in the latest release notes (%s)"
                               % readiness["latest_release"]))
            if readiness["hf8_in_array"] and not prev_ready["hf8_in_array"]:
                alerts.append(("ALERT", "HF8 entered the is_hardfok_active array"))
    return alerts
