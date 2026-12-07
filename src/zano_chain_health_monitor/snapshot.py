"""Build one monitoring round from raw feeds, and print it.

A round record holds fetched_utc, every feed with its status, parsed
values, source timestamp and staleness, the chain section (height,
hashrate, block window stats, PoW/PoS split), the fork section (alt
rate, fork share, lag, and the open alt-count gap), the mempool
section, the fork-readiness section, the staking (est) section, and
the alerts. Change over time is computed from this monitor's own
history, never from any third-party change field.
"""

import datetime

from zano_chain_health_monitor._version import __version__
from zano_chain_health_monitor.analysis import (
    age_seconds,
    alt_stats,
    block_window_stats,
    calibrate_types,
    evaluate_alerts,
    mempool_stats,
    parse_timestamp,
    readiness_section,
    staking_check,
)
from zano_chain_health_monitor.fetch import timestamp_to_iso

__all__ = ["build_round", "fmt_int", "fmt_zano", "history_change", "print_round"]


def fmt_int(value):
    """Format an int with thousand separators, for example 3,935,842."""
    return format(int(value), ",d")


def fmt_zano(value):
    """Format a ZANO amount with 2 decimals, for example 15,532,627.22."""
    return format(float(value), ",.2f")


def build_round(raw, previous_round=None):
    """Turn raw feeds from fetch.collect_round into a round record."""
    fetched_dt = parse_timestamp(raw["fetched_utc"])
    feeds = raw["feeds"]
    record = {
        "tool": "zano-chain-health-monitor",
        "tool_version": __version__,
        "fetched_utc": raw["fetched_utc"],
        "feeds": feeds,
        "chain": None,
        "fork": None,
        "mempool": None,
        "readiness": None,
        "staking": None,
        "alerts": [],
    }

    info = feeds.get("get_info", {})
    blocks_feed = feeds.get("blocks", {})
    alt_feed = feeds.get("alt", {})
    pool_feed = feeds.get("pool", {})
    github_feed = feeds.get("github", {})
    home_feed = feeds.get("homepage", {})

    chain = None
    window = None
    calibrated = False
    if info.get("status") == "ok":
        parsed = info["parsed"]
        chain = {
            "height": parsed["height"],
            "tip_height": parsed["height"] - 1,
            "tip_hash": parsed["last_block_hash"],
            "last_block_timestamp": timestamp_to_iso(parsed["last_block_timestamp"]),
            "tip_actual_timestamp": info.get("source_timestamp"),
            "age_seconds": age_seconds(
                info.get("source_timestamp"), fetched_dt),
            "hashrate_ghs": parsed["hashrate_ghs"],
            "total_coins_zano": parsed["total_coins_zano"],
            "tx_count_getinfo": parsed["tx_count"],
            "tx_per_day": parsed["transactions_cnt_per_day"],
            "seconds_for_10_blocks": parsed["seconds_for_10_blocks"],
            "seconds_for_30_blocks": parsed["seconds_for_30_blocks"],
            "tx_pool_size": parsed["tx_pool_size"],
        }
        if blocks_feed.get("status") == "ok":
            blocks = blocks_feed["parsed"]
            calibrated = calibrate_types(
                blocks, parsed["last_pos_timestamp"], parsed["last_pow_timestamp"],
                parsed["last_block_timestamp"],
                parsed["pos_block_ts_shift_vs_actual"])
            window = block_window_stats(blocks, calibrated)
            window["calibration"] = "ok" if calibrated else "failed (split UNKNOWN)"
            chain["blocks_window"] = window
    record["chain"] = chain

    if chain is not None and alt_feed.get("status") == "ok":
        alts = alt_feed["parsed"]
        block_rate = window["blocks_per_min"] if window else None
        stats = alt_stats(alts, block_rate, info["parsed"]["height"], fetched_dt)
        stats["alt_blocks_count"] = info["parsed"]["alt_blocks_count"]
        # Standing open question from the spike (7 Dec 2026): the
        # endpoint returned 115 rows while get_info reported
        # alt_blocks_count 135, a gap of 20. The monitor fetches at
        # most 25 alts per run (payload cap), so it does not
        # re-enumerate the endpoint every run; both numbers are shown
        # and the gap stays flagged until re-checked by hand.
        stats["endpoint_rows_spike"] = 115
        stats["endpoint_rows_spike_date"] = "2026-12-07"
        stats["alt_count_gap"] = (info["parsed"]["alt_blocks_count"]
                                  - stats["endpoint_rows_spike"])
        stats["alt_count_gap_open"] = True
        record["fork"] = stats
    elif chain is not None:
        record["fork"] = {"error": "alt feed dead: %s"
                          % alt_feed.get("error", "unknown")}

    if pool_feed.get("status") == "ok":
        record["mempool"] = mempool_stats(pool_feed["parsed"], fetched_dt)
    elif pool_feed.get("status") == "error":
        record["mempool"] = {"error": pool_feed.get("error", "unknown")}

    if info.get("status") == "ok" and github_feed.get("status") == "ok":
        record["readiness"] = readiness_section(info["parsed"], github_feed["parsed"])

    if home_feed.get("status") == "ok":
        total_coins = None
        if info.get("status") == "ok":
            total_coins = info["parsed"]["total_coins_zano"]
        prev_staking = None
        if previous_round is not None:
            prev_staking = previous_round.get("staking")
        staking = staking_check(home_feed["parsed"], total_coins, prev_staking)
        if chain is not None:
            staking["tx_count_getinfo"] = chain["tx_count_getinfo"]
            staking["tx_count_mismatch_open"] = (
                staking["homepage_tx_count"] != chain["tx_count_getinfo"])
        record["staking"] = staking

    record["alerts"] = evaluate_alerts(record, previous_round)
    return record


def history_change(rows):
    """Chain growth from this monitor's own history.

    Returns (blocks_added, since_timestamp) between the first and the
    latest round, or None when fewer than two rounds exist or a round
    has no chain section.
    """
    if len(rows) < 2:
        return None
    first = rows[0].get("chain")
    latest = rows[-1].get("chain")
    if not first or not latest:
        return None
    return (latest["tip_height"] - first["tip_height"], rows[0]["fetched_utc"])


def print_round(record):
    """Print one round in human-readable form."""
    print("zano-chain-health-monitor %s - %s"
          % (record["tool_version"], record["fetched_utc"]))
    for name, feed in sorted(record["feeds"].items()):
        if feed.get("status") == "error":
            print("%-10s DEAD: %s" % (name, feed.get("error", "")))
        else:
            age = ""
            if feed.get("source_timestamp"):
                fetched_dt = parse_timestamp(record["fetched_utc"])
                age = " age %.0fs" % age_seconds(feed["source_timestamp"], fetched_dt)
            print("%-10s ok (%d attempt%s)%s"
                  % (name, feed.get("attempts", 1),
                     "s" if feed.get("attempts", 1) != 1 else "", age))
    chain = record.get("chain")
    if chain is not None:
        print("height %s (tip %s), hashrate %.1f GH/s, total coins %s ZANO, "
              "tx/day %d, pool size (get_info) %d"
              % (fmt_int(chain["height"]), fmt_int(chain["tip_height"]),
                 chain["hashrate_ghs"], fmt_zano(chain["total_coins_zano"]),
                 chain["tx_per_day"], chain["tx_pool_size"]))
        print("block time: %d s per 10 blocks, %d s per 30 blocks"
              % (chain["seconds_for_10_blocks"], chain["seconds_for_30_blocks"]))
        window = chain.get("blocks_window")
        if window is not None:
            print("last %d blocks (%.1f min): %.2f blocks/min"
                  % (window["count"], window["span_minutes"], window["blocks_per_min"]))
            if window["pow_count"] is not None:
                print("split: PoW %d (%.1f%%), PoS %d (%.1f%%)"
                      % (window["pow_count"], window["pow_pct"],
                         window["pos_count"], window["pos_pct"]))
            else:
                print("split: UNKNOWN (calibration failed)")
            print("empty blocks (miner tx only): %d (%.1f%%), user tx/block %.2f, "
                  "fees %.2f ZANO"
                  % (window["empty_count"], window["empty_pct"],
                     window["user_tx_per_block"], window["total_fee_zano"]))
    fork = record.get("fork")
    if fork is not None and "error" not in fork:
        print("fork: %d alts in last %.2f h (%.2f/h), fork share %.1f%%, "
              "newest alt height %s (lag %d blocks), alt PoS share %.1f%%"
              % (fork["count"], fork["span_hours"], fork["alt_rate_per_hour"],
                 fork["fork_share_pct"], fmt_int(fork["newest_alt_height"]),
                 fork["lag_blocks"], fork["alt_pos_share_pct"]))
        print("alt count: get_info %d vs endpoint rows (spike 2026-12-07) %d, "
              "gap %d - OPEN QUESTION"
              % (fork["alt_blocks_count"], fork["endpoint_rows_spike"],
                 fork["alt_count_gap"]))
    elif fork is not None:
        print("fork: %s" % fork["error"])
    mempool = record.get("mempool")
    if mempool is not None and "error" not in mempool:
        if mempool["depth"]:
            print("mempool: %d tx, oldest age %.0f s, fees %s-%s ZANO"
                  % (mempool["depth"], mempool["oldest_age_seconds"],
                     fmt_zano(mempool["min_fee_zano"]),
                     fmt_zano(mempool["max_fee_zano"])))
        else:
            print("mempool: empty")
    elif mempool is not None:
        print("mempool: %s" % mempool["error"])
    readiness = record.get("readiness")
    if readiness is not None:
        print("readiness: explorer daemon %s vs latest %s (%s, published %s): %s"
              % (readiness["explorer_daemon_version"], readiness["latest_release"],
                 readiness["version_status"], readiness["latest_published_at"],
                 ("behind by %d builds" % readiness["builds_behind"])
                 if readiness["builds_behind"] else readiness["version_status"]))
        print("hard forks active: %d of %d array entries (%s); HF8: %s"
              % (readiness["hf_active_count"], readiness["hf_array_len"],
                 "#0 stub + HF1-HF7" if readiness["hf_array_len"] == 8
                 else "see array", readiness["hf8_status"]))
        if readiness["hf8_mentioned_in_latest_release"]:
            print("HF8 is mentioned in the latest release notes")
        if readiness["github_rate_limit_remaining"] is not None:
            print("GitHub rate limit remaining: %d"
                  % readiness["github_rate_limit_remaining"])
    staking = record.get("staking")
    if staking is not None:
        print("staking (est, no source timestamp): %s ZANO (%.2f%% of supply), "
              "APY %.4f%% - status %s"
              % (fmt_zano(staking["staked_zano_est"]), staking["staked_pct_est"],
                 staking["apy_est_pct"], staking["status"]))
        if staking.get("tx_count_mismatch_open"):
            print("tx count: homepage %s vs get_info %d - OPEN QUESTION"
                  % (fmt_int(staking["homepage_tx_count"]),
                     staking["tx_count_getinfo"]))
        for problem in staking.get("problems", []):
            print("staking problem: %s" % problem)
    for level, msg in record["alerts"]:
        print("%s: %s" % (level, msg))
    if not record["alerts"]:
        print("OK: no alert threshold breached")
