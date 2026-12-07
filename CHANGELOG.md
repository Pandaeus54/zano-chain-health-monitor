# Changelog

All notable changes to this project will be documented in this file.

## 0.1.0 - 2026-12-07

- First release.
- Feeds: explorer get_info (with the /4294967295 form), get_blocks_details
  (newest 120 blocks), get_alt_blocks_details (newest 25), get_pool_txs_details,
  GitHub /releases/latest, explorer homepage staking cards.
- Panels: height and block rate, PoW/PoS split with per-run calibration,
  empty-block share, alt rate and fork share, mempool, fork readiness,
  staking (estimated only, bounds and cross-round checks).
- Commands: check, history, report. Exit codes 0 / 2 / 1.
- 30+ unit tests with mocked fetch and spike fixtures.
