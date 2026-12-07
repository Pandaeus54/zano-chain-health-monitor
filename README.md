# Zano Chain Health & Fork-Readiness Monitor

A small stdlib-only Python monitor that watches the live Zano chain and
reports its health and fork-readiness, every run, from public endpoints.
It is the third Zano Quest Ecosystem Contribution built in this series
(after the fUSD Reserve Verifier and the Price-Feed & Oracle Consistency
Monitor).

Repository: https://github.com/Pandaeus54/zano-chain-health-monitor
(placeholder until published)

## What it watches

- **Chain height and block rate** from the Zano explorer get_info and a
  120-block window from get_blocks_details.
- **PoW / PoS split** of the newest 120 blocks. The type calibration is
  re-checked every run against two on-chain anchors (the last PoW block
  and the last PoS block). If the calibration fails, the split is
  reported as UNKNOWN, never guessed.
- **Empty-block share**: blocks whose only transaction is the miner
  transaction (tr_count == 1).
- **Alt blocks and fork share**: the 25 newest alt blocks, their rate
  per hour, their lag behind the main tip, and the share of blocks that
  are forks. The monitor does NOT claim a reorg depth or an exact fork
  point: alt blocks carry no previous-block id, so those numbers are
  not computable from the public endpoints.
- **Mempool**: depth, oldest and newest transaction age, fee range.
- **Fork readiness**: the daemon version reported by the explorer
  against the latest GitHub release tag, plus the hard-fork array from
  get_info (HF1 to HF7 active) and the status of HF8, which is
  upcoming and has no announced activation height.
- **Staking (estimated only)**: the explorer homepage "Staked Coins
  (est)" card, with bounds and cross-round consistency checks. If the
  numbers jump or leave bounds, the panel is marked unstable instead
  of being shown as live.

## What it deliberately does not do

- It does not read `block_tself_size` or `size`: both are always "0".
- It does not read `transactions_volume_per_day`: it is always 0.
- It does not read the get_info `mi` field: its meaning is unverified.
- It never calls the GitHub `/tags` endpoint (it lists old tags only);
  only `/releases/latest` is used.
- It does not fetch docs.zano.org (unreachable from this machine via
  urllib) and it never displays the docs version string "2.2.1.506",
  which was seen only in a browser and never re-verified from here.
- It does not claim reorg depth or a fork point.

## Usage

Requires Python 3.10 or newer. No third-party dependencies.

    python3 -m zano_chain_health_monitor check [--data-dir DIR]
    python3 -m zano_chain_health_monitor history [--data-dir DIR]
    python3 -m zano_chain_health_monitor report [--data-dir DIR]

Or install the package and use the `zano-chain-health-monitor` command.

`check` collects one round from the live feeds, appends it to
`data/history.jsonl`, writes `data/report.html`, prints a summary, and
exits 0 (all live, no alert), 2 (at least one alert or one dead
feed), or 1 (all feeds dead). `history` prints past rounds. `report`
regenerates the HTML report from history.

## Polling

Run `check` every 10 to 15 minutes. Each feed is retried up to 6
times with backoff. A partial read is a failure. One dead feed never
stops a run: the round is saved with the dead feed marked, and every
value carries its source timestamp. Values older than one hour are
marked STALE.

## Data

- `data/history.jsonl`: one JSON object per round, append-only.
- `data/report.html`: the latest report, with a fork-share chart.

## Exit codes

- 0: round collected, every feed live, no alert.
- 2: round collected, at least one alert or one dead feed (for
  example the explorer daemon is behind the latest release).
- 1: every feed dead, or a usage error.

## License

MIT. See LICENSE.
