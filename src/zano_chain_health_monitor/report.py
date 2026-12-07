"""Static HTML report rendering (no server, no JavaScript needed)."""

import html

from zano_chain_health_monitor._version import __version__
from zano_chain_health_monitor.fetch import utcnow_iso
from zano_chain_health_monitor.snapshot import fmt_int, fmt_zano, history_change

__all__ = ["render_report", "svg_chart", "write_report"]


def svg_chart(rows, width=720, height=220):
    """Inline SVG line chart of fork share over time."""
    pts = [(r["fetched_utc"], r["fork"]["fork_share_pct"])
           for r in rows
           if r.get("fork") is not None and r["fork"].get("fork_share_pct") is not None]
    if len(pts) < 2:
        return "<p>Not enough rounds yet for a chart (need at least 2 rounds with fork share).</p>"
    values = [v for _, v in pts]
    lo = min(values) - 1.0
    hi = max(values) + 1.0
    span = hi - lo or 1.0
    step_x = width / max(len(pts) - 1, 1)
    coords = []
    for i, (_, v) in enumerate(pts):
        x = 40 + i * step_x * 0.85
        y = 10 + (hi - v) / span * (height - 40)
        coords.append((x, y))
    poly = " ".join("%.1f,%.1f" % (x, y) for x, y in coords)
    circles = "".join(
        '<circle cx="%.1f" cy="%.1f" r="3" fill="#b3541e"/>' % (x, y) for x, y in coords)
    labels = "".join(
        '<text x="%.1f" y="%.1f" font-size="10" fill="#555">%.1f%%</text>' % (x, y - 8, v)
        for (x, y), (_, v) in zip(coords, pts))
    first = pts[0][0][:10]
    last = pts[-1][0][:10]
    return (
        '<svg width="%d" height="%d" viewBox="0 0 %d %d" xmlns="http://www.w3.org/2000/svg">'
        '<polyline points="%s" fill="none" stroke="#b3541e" stroke-width="2"/>%s%s'
        '<text x="40" y="%d" font-size="10" fill="#555">%s</text>'
        '<text x="%d" y="%d" font-size="10" fill="#555" text-anchor="end">%s</text>'
        '</svg>'
        % (width + 40, height, width + 40, height, poly, circles, labels,
           height - 4, first, width + 30, height - 4, last)
    )


def _section_rows(latest):
    """HTML table rows for the latest round, one row per panel value."""
    esc = html.escape
    rows = ""
    chain = latest.get("chain")
    if chain is not None:
        rows += ("<tr><td>Height</td><td>%s</td><td>tip %s</td></tr>"
                 % (fmt_int(chain["height"]), fmt_int(chain["tip_height"])))
        rows += ("<tr><td>Hashrate</td><td>%.1f GH/s</td><td>350-block window</td></tr>"
                 % chain["hashrate_ghs"])
        rows += ("<tr><td>Total coins</td><td>%s ZANO</td><td>get_info</td></tr>"
                 % fmt_zano(chain["total_coins_zano"]))
        rows += ("<tr><td>Tx per day</td><td>%d</td><td>get_info</td></tr>"
                 % chain["tx_per_day"])
        rows += ("<tr><td>Block time</td><td>%d s / 10 blocks, %d s / 30 blocks</td>"
                 "<td>get_info</td></tr>"
                 % (chain["seconds_for_10_blocks"], chain["seconds_for_30_blocks"]))
        window = chain.get("blocks_window")
        if window is not None:
            rows += ("<tr><td>Block rate</td><td>%.2f blocks/min</td>"
                     "<td>last %d blocks, %.1f min span</td></tr>"
                     % (window["blocks_per_min"], window["count"], window["span_minutes"]))
            if window["pow_count"] is not None:
                rows += ("<tr><td>PoW/PoS split</td><td>PoW %d (%.1f%%), PoS %d (%.1f%%)</td>"
                         "<td>calibration ok</td></tr>"
                         % (window["pow_count"], window["pow_pct"],
                            window["pos_count"], window["pos_pct"]))
            else:
                rows += ("<tr><td>PoW/PoS split</td><td>UNKNOWN</td>"
                         "<td>calibration failed</td></tr>")
            rows += ("<tr><td>Empty blocks</td><td>%d (%.1f%%)</td>"
                     "<td>miner tx only, tr_count == 1</td></tr>"
                     % (window["empty_count"], window["empty_pct"]))
            rows += ("<tr><td>User tx per block</td><td>%.2f</td><td>window</td></tr>"
                     % window["user_tx_per_block"])
            rows += ("<tr><td>Fees in window</td><td>%.2f ZANO</td><td>window</td></tr>"
                     % window["total_fee_zano"])
    fork = latest.get("fork")
    if fork is not None and "error" not in fork:
        rows += ("<tr><td>Fork share</td><td>%.1f%%</td><td>%d alts in %.2f h</td></tr>"
                 % (fork["fork_share_pct"], fork["count"], fork["span_hours"]))
        rows += ("<tr><td>Alt rate</td><td>%.2f alts/hour</td><td>newest 25 alts</td></tr>"
                 % fork["alt_rate_per_hour"])
        rows += ("<tr><td>Alt lag</td><td>%d blocks</td><td>newest alt height %s</td></tr>"
                 % (fork["lag_blocks"], fmt_int(fork["newest_alt_height"])))
        rows += ("<tr><td>Alt PoS share</td><td>%.1f%%</td><td>newest 25 alts</td></tr>"
                 % fork["alt_pos_share_pct"])
        rows += ("<tr><td>Alt count gap</td><td>get_info %d vs endpoint rows (spike) %d, "
                 "gap %d</td><td>OPEN QUESTION</td></tr>"
                 % (fork["alt_blocks_count"], fork["endpoint_rows_spike"],
                    fork["alt_count_gap"]))
    mempool = latest.get("mempool")
    if mempool is not None and "error" not in mempool:
        if mempool["depth"]:
            rows += ("<tr><td>Mempool</td><td>%d tx, oldest age %.0f s</td>"
                     "<td>fees %s-%s ZANO</td></tr>"
                     % (mempool["depth"], mempool["oldest_age_seconds"],
                        fmt_zano(mempool["min_fee_zano"]),
                        fmt_zano(mempool["max_fee_zano"])))
        else:
            rows += "<tr><td>Mempool</td><td>empty</td><td>-</td></tr>"
    readiness = latest.get("readiness")
    if readiness is not None:
        rows += ("<tr><td>Explorer daemon</td><td>%s</td><td>vs latest %s: %s</td></tr>"
                 % (esc(readiness["explorer_daemon_version"]),
                    esc(readiness["latest_release"]),
                    esc(readiness["version_status"])))
        rows += ("<tr><td>Hard forks</td><td>%d of %d active</td><td>HF8: %s</td></tr>"
                 % (readiness["hf_active_count"], readiness["hf_array_len"],
                    esc(readiness["hf8_status"])))
    staking = latest.get("staking")
    if staking is not None:
        rows += ("<tr><td>Staked (est)</td><td>%s ZANO (%.2f%%), APY %.4f%%</td>"
                 "<td>status %s, no source timestamp</td></tr>"
                 % (fmt_zano(staking["staked_zano_est"]), staking["staked_pct_est"],
                    staking["apy_est_pct"], esc(staking["status"])))
    return rows


def render_report(rows):
    """Render the full HTML report document for stored rounds."""
    latest = rows[-1]
    esc = html.escape
    fork = latest.get("fork")
    if fork is not None and fork.get("fork_share_pct") is not None:
        headline = ("<p><span class=\"big\">%.1f%%</span> fork share "
                    "(%d alts in the last %.2f h, lag %d blocks)</p>"
                    % (fork["fork_share_pct"], fork["count"],
                       fork["span_hours"], fork["lag_blocks"]))
    else:
        headline = "<p>Fork share not computable in the latest round.</p>"
    alert_html = ""
    for level, msg in latest.get("alerts", []):
        alert_html += '<p class="alert %s">%s: %s</p>' % (level.lower(), esc(level), esc(msg))
    if not alert_html:
        alert_html = '<p class="alert ok">OK: no alert threshold breached.</p>'

    feed_rows = ""
    for name in sorted(latest["feeds"]):
        feed = latest["feeds"][name]
        if feed.get("status") == "ok":
            feed_rows += (
                "<tr><td>%s</td><td>ok</td><td>%s</td><td>%d</td></tr>"
                % (esc(name), esc(feed.get("source_timestamp") or "none (fetch time only)"),
                   feed.get("attempts", 1)))
        else:
            feed_rows += (
                "<tr><td>%s</td><td>DEAD: %s</td><td>-</td><td>%d</td></tr>"
                % (esc(name), esc(feed.get("error", "")), feed.get("attempts", 0)))

    history_rows = ""
    for row in reversed(rows):
        chain = row.get("chain") or {}
        fk = row.get("fork") or {}
        history_rows += (
            "<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%d/%d</td><td>%s</td></tr>"
            % (esc(row["fetched_utc"]),
               fmt_int(chain["height"]) if chain.get("height") else "-",
               ("%.1f%%" % fk["fork_share_pct"]) if fk.get("fork_share_pct") is not None else "-",
               ("%d/%d" % (chain.get("blocks_window", {}).get("pow_count") or 0,
                           chain.get("blocks_window", {}).get("pos_count") or 0))
               if chain.get("blocks_window") and chain["blocks_window"].get("pow_count") is not None else "-",
               ("%d" % fk["lag_blocks"]) if fk.get("lag_blocks") is not None else "-",
               sum(1 for f in row["feeds"].values() if f.get("status") == "ok"),
               len(row["feeds"]),
               esc("; ".join(m for _, m in row.get("alerts", [])) or "none")))
    change = history_change(rows)
    change_html = ""
    if change is not None:
        blocks_added, since = change
        change_html = ("<p>Chain grew by %d blocks since the first round "
                       "(%s, computed from this monitor's own history).</p>"
                       % (blocks_added, esc(since)))
    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Zano Chain Health and Fork-Readiness Monitor - report</title>
<style>
body { font-family: system-ui, sans-serif; max-width: 860px; margin: 2em auto; padding: 0 1em; color: #222; }
h1 { font-size: 1.6em; } h2 { font-size: 1.2em; margin-top: 1.5em; }
table { border-collapse: collapse; width: 100%%; font-size: 0.9em; }
th, td { border: 1px solid #ccc; padding: 4px 8px; text-align: right; }
th:first-child, td:first-child { text-align: left; }
.alert { padding: 0.5em 0.8em; border-left: 4px solid #888; background: #f5f5f5; }
.alert.alert { border-color: #b3261e; background: #fdecea; }
.alert.ok { border-color: #2e7d32; background: #e8f5e9; }
.big { font-size: 2em; font-weight: bold; }
.muted { color: #555; font-size: 0.9em; }
</style>
</head>
<body>
<h1>Zano Chain Health and Fork-Readiness Monitor %s</h1>
<p class="muted">Community monitoring tool. Not affiliated with Zano, the
Zano explorer, or hyle-team. Data sources are public feeds, no API key,
no wallet, no sign-in. Report generated %s from %d round(s).</p>
<h2>Latest round (%s)</h2>
%s
%s
<h2>Fork share trend</h2>
%s
<h2>Latest panel values</h2>
<table>
<tr><th>Panel</th><th>Value</th><th>Source</th></tr>
%s
</table>
<h2>Feed status</h2>
<table>
<tr><th>Feed</th><th>Status</th><th>Source timestamp</th><th>Attempts</th></tr>
%s
</table>
<h2>History</h2>
<table>
<tr><th>Fetched (UTC)</th><th>Height</th><th>Fork share</th><th>PoW/PoS</th>
<th>Alt lag</th><th>Feeds OK</th><th>Alerts</th></tr>
%s
</table>
%s
<h2>How the numbers are computed</h2>
<p>Block type "0" = PoS, "1" = PoW, re-verified every run against the
get_info anchors (last PoW timestamp and last PoS timestamp minus the
PoS timestamp shift); when calibration fails the split is UNKNOWN.
Fork share = alt count / (alt count + main blocks produced in the same
span), where the span comes from the newest 25 alts (actual_timestamp,
never the shifted timestamp) and main blocks from the measured block
rate of the same round. Lag = get_info height - newest alt height.
Reorg depth is never claimed: alt blocks carry no prev_id. Staking is
(est) only: the homepage cards carry no timestamp. Alert when a feed
value is stale over 1 hour, when the explorer daemon is behind the
latest release, or when HF8 newly appears in the release notes or the
hard-fork array.</p>
<p class="muted">Nothing here is financial advice. Block size and tx volume
are never reported: the explorer returns "0" for both because amounts
are hidden. See README.md and VERIFIKASI.md.</p>
</body>
</html>
""" % (
        esc(__version__),
        esc(utcnow_iso()),
        len(rows),
        esc(latest["fetched_utc"]),
        headline,
        alert_html,
        svg_chart(rows),
        _section_rows(latest),
        feed_rows,
        history_rows,
        change_html,
    )


def write_report(rows, out_path):
    """Write the rendered report to a file. Returns the path."""
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(render_report(rows))
    return out_path
