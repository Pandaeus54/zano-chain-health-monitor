"""Command-line interface for the Zano Chain Health Monitor.

Commands:
  check    poll every feed once, print the chain health panels, save
           the round to history
  history  show stored rounds
  report   render a static HTML report from stored rounds

Exit codes for check: 0 normal (every feed live, no alert), 2 alert
(a feed dead, a feed stale over 1 hour, explorer daemon behind the
latest release, or HF8 newly appearing), 1 fatal (every feed dead,
or the round could not be saved). history and report exit 1 when no
rounds exist.
"""

import argparse
import os
import sys

from zano_chain_health_monitor import __version__
from zano_chain_health_monitor.fetch import collect_round
from zano_chain_health_monitor.report import write_report
from zano_chain_health_monitor.snapshot import build_round, history_change, print_round
from zano_chain_health_monitor.store import history_path, load_history, save_round

__all__ = ["main"]


def _data_dir(args):
    """Resolve the data directory: explicit flag, else ./data."""
    if args.data_dir is not None:
        return args.data_dir
    return os.path.join(os.getcwd(), "data")


def cmd_check(args):
    """Poll all feeds, print the round, and save it."""
    data_dir = _data_dir(args)
    previous = load_history(data_dir)
    try:
        raw = collect_round()
    except Exception as exc:  # noqa: BLE001 - collect_round catches per feed
        print("ERROR: round collection failed: %s" % exc, file=sys.stderr)
        return 1
    record = build_round(raw, previous[-1] if previous else None)
    print_round(record)
    try:
        save_round(data_dir, record)
        write_report(load_history(data_dir),
                     os.path.join(data_dir, "report.html"))
    except OSError as exc:
        print("ERROR: could not save round: %s" % exc, file=sys.stderr)
        return 1
    print("round saved to %s" % history_path(data_dir))
    ok_feeds = sum(1 for f in record["feeds"].values() if f.get("status") == "ok")
    if ok_feeds == 0:
        print("FATAL: every feed is dead", file=sys.stderr)
        return 1
    if record["alerts"] or ok_feeds < len(record["feeds"]):
        return 2
    return 0


def cmd_history(args):
    """Print stored rounds, newest last, plus chain growth."""
    rows = load_history(_data_dir(args))
    if not rows:
        print("no rounds yet - run `check` first")
        return 0
    rows = rows[-args.limit:]
    print("%-20s %-12s %-11s %-10s %-9s %s" % (
        "fetched (UTC)", "height", "fork share", "split", "feeds OK", "alerts"))
    for row in rows:
        chain = row.get("chain") or {}
        fork = row.get("fork") or {}
        window = chain.get("blocks_window") or {}
        split = "-"
        if window.get("pow_count") is not None:
            split = "%d/%d" % (window["pow_count"], window["pos_count"])
        print("%-20s %-12s %-11s %-10s %-9s %s" % (
            row["fetched_utc"],
            fmt_int(chain["height"]) if chain.get("height") else "-",
            ("%.1f%%" % fork["fork_share_pct"]) if fork.get("fork_share_pct") is not None else "-",
            split,
            "%d/%d" % (sum(1 for f in row["feeds"].values() if f.get("status") == "ok"),
                       len(row["feeds"])),
            len(row.get("alerts", []))))
    change = history_change(load_history(_data_dir(args)))
    if change is not None:
        blocks_added, since = change
        print("chain grew by %d blocks since first round (%s)"
              % (blocks_added, since))
    return 0


def fmt_int(value):
    """Format an int with thousand separators."""
    return format(int(value), ",d")


def cmd_report(args):
    """Render the static HTML report from stored rounds."""
    data_dir = _data_dir(args)
    rows = load_history(data_dir)
    if not rows:
        print("no rounds yet - run `check` first")
        return 1
    out_path = args.out or os.path.join(data_dir, "report.html")
    write_report(rows, out_path)
    print("report written to %s" % out_path)
    return 0


def build_parser():
    """Build the argument parser."""
    parser = argparse.ArgumentParser(
        prog="zano-chain-health-monitor",
        description="Monitor Zano chain health and fork readiness.")
    parser.add_argument("--version", action="version",
                        version="zano-chain-health-monitor " + __version__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("check", help="poll every feed once and save the round")
    p.add_argument("--data-dir", default=None)
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("history", help="show stored rounds")
    p.add_argument("--data-dir", default=None)
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_history)

    p = sub.add_parser("report", help="render a static HTML report")
    p.add_argument("--data-dir", default=None)
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_report)
    return parser


def main(argv=None):
    """Entry point for the zano-chain-health-monitor console script."""
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
