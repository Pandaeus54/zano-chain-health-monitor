"""Tests for the Zano Chain Health Monitor. Stdlib unittest only.

No live network in tests: fetch is either mocked (urlopen) or replaced
with a fake request function fed by canned bodies. Fixtures come from
the spike raw snapshots where noted, or are hand-written small payloads.
"""

import datetime
import http.client
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from zano_chain_health_monitor import __version__  # noqa: E402
from zano_chain_health_monitor.analysis import (  # noqa: E402
    alt_stats,
    block_window_stats,
    calibrate_types,
    compare_versions,
    is_stale,
    mempool_stats,
    parse_daemon_version,
    readiness_section,
    staking_check,
)
from zano_chain_health_monitor.fetch import (  # noqa: E402
    ALT_URL,
    BLOCKS_URL,
    EXPLORER_HOME_URL,
    GET_INFO_URL,
    GITHUB_LATEST_URL,
    POOL_URL,
    FetchError,
    collect_round,
    html_to_text,
    parse_alt_blocks,
    parse_blocks_window,
    parse_explorer_homepage,
    parse_get_info,
    parse_github_latest,
    parse_pool_txs,
    request,
)
from zano_chain_health_monitor.report import render_report  # noqa: E402
from zano_chain_health_monitor.snapshot import build_round  # noqa: E402
from zano_chain_health_monitor.store import load_history, save_round  # noqa: E402

SPIKE_RAW = os.path.expanduser(
    "~/workspace/zano-quest/chain-health-monitor-spike/raw")
PROJECT_ROOT = os.path.join(os.path.dirname(__file__), "..")

FETCHED_UTC = "2026-12-07T06:52:30Z"


def load_raw(*parts):
    with open(os.path.join(SPIKE_RAW, *parts), encoding="utf-8") as fh:
        return fh.read()


def load_json(*parts):
    return json.loads(load_raw(*parts))


def make_fake(mapping):
    """Build a fake request_fn from {(url, data_json_or_None): (status, body, date, headers)}."""
    def fake(url, data=None):
        key = (url, json.dumps(data, sort_keys=True) if data is not None else None)
        if key not in mapping:
            raise FetchError("unexpected request: %r" % (key,))
        status, body, http_date, headers = mapping[key]
        if isinstance(body, Exception):
            raise body
        if isinstance(body, str):
            body = body.encode("utf-8")
        return status, body, http_date, 1, headers
    return fake


def spike_mapping(github_body=None):
    """Fake mapping replaying the spike round 1/2 bodies."""
    get_info = load_raw("round1", "get_info.json")
    blocks = load_raw("round2", "get_blocks_details_recent120.json")
    alts = load_json("round1", "get_alt_blocks_details_0_100.json")[:25]
    pool = load_raw("round1", "get_pool_txs_details.json")
    github = load_json("round1", "github_releases_latest.json")
    if github_body is not None:
        github = dict(github)
        github["body"] = github_body
        github["tag_name"] = "2.2.3.600"
    home = load_raw("round3", "explorer_home.html")
    return {
        (GET_INFO_URL, None): (200, get_info, "Sun, 07 Dec 2026 06:52:30 GMT", {}),
        (BLOCKS_URL + "/3935722/120", None): (200, blocks, None, {}),
        (ALT_URL + "/0/25", None): (200, json.dumps(alts), None, {}),
        (POOL_URL, None): (200, pool, None, {}),
        (GITHUB_LATEST_URL, None): (200, json.dumps(github), None,
                                    {"x-ratelimit-remaining": "59"}),
        (EXPLORER_HOME_URL, None): (200, home, None, {}),
    }


def spike_round(fetched_utc=FETCHED_UTC, mapping=None):
    """A full fake round built from the spike fixtures."""
    raw = collect_round(make_fake(mapping or spike_mapping()),
                        fetched_utc=fetched_utc)
    return build_round(raw)


class TestGetInfo(unittest.TestCase):
    def test_parse_get_info_round1(self):
        parsed = parse_get_info(load_json("round1", "get_info.json"))
        self.assertEqual(parsed["height"], 3935842)
        self.assertEqual(parsed["last_block_timestamp"], 1796627190)
        self.assertEqual(parsed["last_pos_timestamp"], 1796627190)
        self.assertEqual(parsed["last_pow_timestamp"], 1796626141)
        self.assertEqual(parsed["alt_blocks_count"], 135)
        self.assertEqual(parsed["version"], "2.2.3.600[e53cc8b]")
        self.assertEqual(len(parsed["is_hardfok_active"]), 8)
        self.assertTrue(all(parsed["is_hardfok_active"]))
        self.assertAlmostEqual(parsed["hashrate_ghs"], 249.1378191, places=4)
        self.assertAlmostEqual(parsed["total_coins_zano"], 15532627.22, places=2)
        self.assertEqual(parsed["tx_count"], 2216492)
        self.assertEqual(parsed["seconds_for_10_blocks"], 597)
        self.assertEqual(parsed["seconds_for_30_blocks"], 1545)
        self.assertEqual(parsed["transactions_cnt_per_day"], 1151)
        self.assertEqual(parsed["tx_pool_size"], 3)
        self.assertEqual(parsed["pos_block_ts_shift_vs_actual"], 991)
        # The `mi` field is never read: it must not appear in the output.
        self.assertNotIn("mi", parsed)
        self.assertNotIn("transactions_volume_per_day", parsed)

    def test_parse_get_info_missing_field_raises(self):
        payload = load_json("round1", "get_info.json")
        del payload["result"]["version"]
        with self.assertRaises(ValueError):
            parse_get_info(payload)

    def test_parse_get_info_degraded_has_zero_anchors(self):
        """The no-param get_info is degraded: last_pos/last_pow are 0."""
        parsed = parse_get_info(load_json("round1", "get_info_noparam.json"))
        self.assertEqual(parsed["last_pos_timestamp"], 0)
        self.assertEqual(parsed["last_pow_timestamp"], 0)


class TestBlocksWindow(unittest.TestCase):
    def test_parse_blocks_window_round2(self):
        blocks = parse_blocks_window(
            load_json("round2", "get_blocks_details_recent120.json"), 3935841, 120)
        self.assertEqual(len(blocks), 120)
        self.assertEqual(blocks[0]["height"], 3935722)
        self.assertEqual(blocks[-1]["height"], 3935841)
        self.assertEqual(blocks[-1]["timestamp"], 1796626199)
        self.assertEqual(blocks[-1]["type"], "0")
        # Only the needed fields are kept: no object_in_json, no size.
        self.assertEqual(set(blocks[0].keys()),
                         {"height", "timestamp", "type", "tr_count", "total_fee"})

    def test_parse_blocks_window_wrong_tip_raises(self):
        payload = load_json("round2", "get_blocks_details_recent120.json")
        with self.assertRaises(ValueError):
            parse_blocks_window(payload, 3935842, 120)

    def test_parse_blocks_window_short_raises(self):
        payload = load_json("round2", "get_blocks_details_recent120.json")[:100]
        with self.assertRaises(ValueError):
            parse_blocks_window(payload, 3935841, 120)

    def test_parse_blocks_window_noncontiguous_raises(self):
        payload = load_json("round2", "get_blocks_details_recent120.json")
        payload[10] = dict(payload[10])
        payload[10]["height"] = 3935000
        with self.assertRaises(ValueError):
            parse_blocks_window(payload, 3935841, 120)


class TestCalibration(unittest.TestCase):
    def _blocks(self):
        return parse_blocks_window(
            load_json("round2", "get_blocks_details_recent120.json"), 3935841, 120)

    def test_calibration_ok_two_anchors(self):
        self.assertTrue(calibrate_types(self._blocks(), 1796627190, 1796626141,
                                        1796627190, 991))

    def test_calibration_fails_when_type_flipped(self):
        blocks = self._blocks()
        flipped = [dict(b) for b in blocks]
        for b in flipped:
            if b["timestamp"] == 1796626141:
                b["type"] = "0"
        self.assertFalse(calibrate_types(flipped, 1796627190, 1796626141,
                                         1796627190, 991))

    def test_calibration_fails_on_degraded_anchors(self):
        self.assertFalse(calibrate_types(self._blocks(), 0, 0, 1796627190, 991))

    def _collision_blocks(self):
        # Round 4 (7 Des 2026, live): timestamp 1796627686 held two blocks,
        # the PoW tip (height 3935879, type "1") and a PoS block
        # (height 3935878, type "0"). last_pos 1796628315, shift 629.
        return [
            {"height": 3935877, "timestamp": 1796627680, "type": "0",
             "tr_count": 1, "total_fee": 0},
            {"height": 3935878, "timestamp": 1796627686, "type": "0",
             "tr_count": 1, "total_fee": 0},
            {"height": 3935879, "timestamp": 1796627686, "type": "1",
             "tr_count": 2, "total_fee": 10000000000},
        ]

    def test_calibration_ok_when_two_blocks_share_anchor_timestamp(self):
        self.assertTrue(calibrate_types(self._collision_blocks(), 1796628315,
                                        1796627686, 1796627686, 629))

    def test_calibration_fails_when_pos_anchor_timestamp_missing(self):
        # Shift 630 moves the PoS anchor to 1796627685, where no block
        # exists: the anchor must fail, not fall back to a neighbour.
        self.assertFalse(calibrate_types(self._collision_blocks(), 1796628315,
                                         1796627686, 1796627686, 630))

    def test_block_window_stats_spike_numbers(self):
        stats = block_window_stats(self._blocks(), True)
        self.assertEqual(stats["count"], 120)
        self.assertAlmostEqual(stats["span_minutes"], 96.77, places=1)
        self.assertAlmostEqual(stats["blocks_per_min"], 1.24, places=2)
        self.assertEqual(stats["pow_count"], 65)
        self.assertEqual(stats["pos_count"], 55)
        self.assertAlmostEqual(stats["pow_pct"], 54.17, places=1)
        self.assertAlmostEqual(stats["pos_pct"], 45.83, places=1)
        self.assertEqual(stats["empty_count"], 92)
        self.assertAlmostEqual(stats["empty_pct"], 76.67, places=1)
        self.assertAlmostEqual(stats["user_tx_per_block"], 0.825, places=3)
        self.assertAlmostEqual(stats["total_fee_zano"], 0.99, places=2)

    def test_block_window_stats_uncalibrated_split_unknown(self):
        stats = block_window_stats(self._blocks(), False)
        self.assertIsNone(stats["pow_count"])
        self.assertIsNone(stats["pos_count"])
        self.assertIsNone(stats["pow_pct"])
        self.assertIsNone(stats["pos_pct"])
        self.assertEqual(stats["empty_count"], 92)


class TestAltBlocks(unittest.TestCase):
    def test_parse_alt_blocks_round1(self):
        alts = parse_alt_blocks(
            load_json("round1", "get_alt_blocks_details_0_100.json"))
        self.assertEqual(len(alts), 100)
        self.assertEqual(alts[0]["height"], 3935841)
        self.assertEqual(alts[0]["timestamp"], 1796627190)
        self.assertEqual(alts[0]["actual_timestamp"], 1796626200)
        self.assertEqual(alts[0]["type"], 0)
        # Only the needed fields are kept: no transactions_details, no size.
        self.assertEqual(set(alts[0].keys()),
                         {"height", "timestamp", "actual_timestamp", "type", "is_orphan"})
        self.assertEqual(sum(1 for a in alts if a["type"] == 0), 97)

    def test_alt_stats_25_newest_spike_numbers(self):
        alts = parse_alt_blocks(
            load_json("round1", "get_alt_blocks_details_0_100.json"))[:25]
        fetched = datetime.datetime(2026, 12, 7, 6, 52, 30,
                                    tzinfo=datetime.timezone.utc)
        stats = alt_stats(alts, 1.2401, 3935842, fetched)
        self.assertEqual(stats["count"], 25)
        self.assertEqual(stats["newest_alt_height"], 3935841)
        self.assertEqual(stats["lag_blocks"], 1)
        self.assertAlmostEqual(stats["span_hours"], 2.86, places=2)
        self.assertAlmostEqual(stats["alt_rate_per_hour"], 8.74, places=1)
        self.assertAlmostEqual(stats["fork_share_pct"], 10.51, places=1)
        self.assertAlmostEqual(stats["alt_pos_share_pct"], 92.0, places=1)
        self.assertAlmostEqual(stats["newest_alt_age_seconds"], 150.0, places=0)

    def test_alt_age_uses_actual_timestamp_not_shifted(self):
        """A PoS alt timestamp is ~990 s ahead of its actual time."""
        fetched = datetime.datetime(2026, 12, 7, 6, 52, 30,
                                    tzinfo=datetime.timezone.utc)
        alts = [{"height": 3935841, "timestamp": 1796627190,
                 "actual_timestamp": 1796626200, "type": 0, "is_orphan": True}]
        stats = alt_stats(alts, 1.24, 3935842, fetched)
        self.assertAlmostEqual(stats["newest_alt_age_seconds"], 150.0, places=0)

    def test_alt_stats_empty(self):
        fetched = datetime.datetime(2026, 12, 7, 6, 52, 30,
                                    tzinfo=datetime.timezone.utc)
        stats = alt_stats([], 1.24, 3935842, fetched)
        self.assertEqual(stats["count"], 0)
        self.assertIsNone(stats["fork_share_pct"])


class TestPoolAndGithub(unittest.TestCase):
    def test_parse_pool_txs_round1(self):
        txs = parse_pool_txs(load_json("round1", "get_pool_txs_details.json"))
        self.assertEqual(len(txs), 3)
        self.assertTrue(all(t["fee"] == 10000000000 for t in txs))
        self.assertEqual(txs[0]["timestamp"], 1796626210)

    def test_parse_pool_txs_empty_pool_is_empty_list(self):
        """Verified live 2026-12-07: an empty pool returns
        {"result": {"status": "OK"}} with no txs key at all."""
        self.assertEqual(parse_pool_txs({"result": {"status": "OK"}}), [])
        self.assertEqual(parse_pool_txs({"result": {"status": "OK", "txs": []}}), [])

    def test_parse_pool_txs_missing_result_raises(self):
        with self.assertRaises(ValueError):
            parse_pool_txs({})
        with self.assertRaises(ValueError):
            parse_pool_txs({"result": {"status": "FAIL"}})

    def test_mempool_stats_spike_numbers(self):
        txs = parse_pool_txs(load_json("round1", "get_pool_txs_details.json"))
        fetched = datetime.datetime(2026, 12, 7, 6, 52, 30,
                                    tzinfo=datetime.timezone.utc)
        stats = mempool_stats(txs, fetched)
        self.assertEqual(stats["depth"], 3)
        self.assertAlmostEqual(stats["oldest_age_seconds"], 141.0, places=0)
        self.assertAlmostEqual(stats["newest_age_seconds"], 85.0, places=0)
        self.assertAlmostEqual(stats["min_fee_zano"], 0.01, places=4)
        self.assertAlmostEqual(stats["max_fee_zano"], 0.01, places=4)

    def test_parse_github_latest_round1(self):
        headers = {"x-ratelimit-remaining": "59"}
        parsed = parse_github_latest(
            load_json("round1", "github_releases_latest.json"), headers)
        self.assertEqual(parsed["tag_name"], "2.2.3.609")
        self.assertEqual(parsed["published_at"], "2026-11-16T15:27:14Z")
        self.assertFalse(parsed["prerelease"])
        self.assertEqual(parsed["rate_limit_remaining"], 59)
        self.assertTrue(parsed["hf8_mentioned"])

    def test_parse_daemon_version_strips_bracket(self):
        self.assertEqual(parse_daemon_version("2.2.3.600[e53cc8b]"), "2.2.3.600")
        self.assertEqual(parse_daemon_version("2.2.3.609"), "2.2.3.609")

    def test_compare_versions(self):
        self.assertEqual(compare_versions("2.2.3.600", "2.2.3.609"), ("behind", 9))
        self.assertEqual(compare_versions("2.2.3.609", "2.2.3.609"), ("current", 0))
        self.assertEqual(compare_versions("2.2.3.609", "2.2.3.600"), ("ahead", -9))
        self.assertEqual(compare_versions("2.2.3.600", "2.2.4.0"),
                         ("different line", None))

    def test_readiness_section_round1(self):
        info = parse_get_info(load_json("round1", "get_info.json"))
        github = parse_github_latest(
            load_json("round1", "github_releases_latest.json"),
            {"x-ratelimit-remaining": "59"})
        ready = readiness_section(info, github)
        self.assertEqual(ready["explorer_daemon_version"], "2.2.3.600")
        self.assertEqual(ready["latest_release"], "2.2.3.609")
        self.assertEqual(ready["version_status"], "behind")
        self.assertEqual(ready["builds_behind"], 9)
        self.assertEqual(ready["hf_array_len"], 8)
        self.assertEqual(ready["hf_active_count"], 8)
        self.assertFalse(ready["hf8_in_array"])
        self.assertIn("upcoming", ready["hf8_status"])
        self.assertTrue(ready["hf8_mentioned_in_latest_release"])
        self.assertEqual(ready["github_rate_limit_remaining"], 59)


class TestHomepageAndStaking(unittest.TestCase):
    def test_parse_explorer_homepage_round3(self):
        parsed = parse_explorer_homepage(
            html_to_text(load_raw("round3", "explorer_home.html")))
        self.assertAlmostEqual(parsed["staked_zano_est"], 11335714.24, places=2)
        self.assertAlmostEqual(parsed["staked_pct_est"], 72.98, places=2)
        self.assertAlmostEqual(parsed["apy_est_pct"], 2.3183, places=4)
        self.assertEqual(parsed["homepage_tx_count"], 6152341)

    def test_parse_explorer_homepage_missing_card_raises(self):
        with self.assertRaises(ValueError):
            parse_explorer_homepage("nothing here at all")

    def test_staking_check_est_when_consistent(self):
        parsed = parse_explorer_homepage(
            html_to_text(load_raw("round3", "explorer_home.html")))
        record = staking_check(parsed, 15532627.22, None)
        self.assertEqual(record["status"], "est")
        self.assertEqual(record["problems"], [])

    def test_staking_check_unstable_on_big_jump(self):
        parsed = parse_explorer_homepage(
            html_to_text(load_raw("round3", "explorer_home.html")))
        prev = {"staked_zano_est": 11000000.0}
        record = staking_check(parsed, 15532627.22, prev)
        self.assertEqual(record["status"], "unstable")
        self.assertAlmostEqual(record["jump_pct"], 3.05, places=1)
        self.assertTrue(record["problems"])

    def test_staking_check_unstable_when_staked_exceeds_total(self):
        parsed = {"staked_zano_est": 16000000.0, "staked_pct_est": 72.98,
                  "apy_est_pct": 2.3183, "homepage_tx_count": 6152341}
        record = staking_check(parsed, 15532627.22, None)
        self.assertEqual(record["status"], "unstable")


class TestStalenessAndTransport(unittest.TestCase):
    def test_is_stale_boundary(self):
        fetched = datetime.datetime(2026, 12, 7, 7, 0, 0, tzinfo=datetime.timezone.utc)
        self.assertFalse(is_stale("2026-12-07T06:00:00Z", fetched))
        self.assertTrue(is_stale("2026-12-07T05:59:59Z", fetched))

    def test_incomplete_read_is_failure_not_data(self):
        """A truncated body must raise FetchError; nothing is returned to parse."""
        class FakeResp(object):
            status = 200
            headers = {}
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                return False
            def read(self):
                raise http.client.IncompleteRead(b"x" * 8880)
        with mock.patch("urllib.request.urlopen", return_value=FakeResp()):
            with self.assertRaises(FetchError):
                request("https://example.invalid/x", tries=2, sleep_fn=lambda s: None)

    def test_retry_on_transient_then_success(self):
        import urllib.error
        class FakeResp(object):
            status = 200
            def __init__(self, body):
                self._body = body
                self.headers = {"Date": None}
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                return False
            def read(self):
                return self._body
        calls = {"n": 0}
        def flaky(req, timeout=None):
            calls["n"] += 1
            if calls["n"] < 3:
                raise urllib.error.URLError("boom")
            return FakeResp(b'{"result": {}}')
        with mock.patch("urllib.request.urlopen", side_effect=flaky):
            status, raw, _date, attempts, _hdrs = request(
                "https://example.invalid/x", tries=6, sleep_fn=lambda s: None)
        self.assertEqual(status, 200)
        self.assertEqual(attempts, 3)

    def test_no_retry_on_400(self):
        import urllib.error
        def fail400(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=fail400):
            with self.assertRaises(FetchError) as ctx:
                request("https://example.invalid/x", tries=6, sleep_fn=lambda s: None)
        self.assertEqual(ctx.exception.status, 400)


class TestFullRound(unittest.TestCase):
    def test_spike_round_numbers(self):
        record = spike_round()
        self.assertEqual(record["chain"]["height"], 3935842)
        self.assertEqual(record["chain"]["tip_height"], 3935841)
        # get_info source timestamp is the tip block ACTUAL time
        # (06:49:59Z), not the PoS-shifted last_block_timestamp (07:06:30Z).
        self.assertEqual(record["feeds"]["get_info"]["source_timestamp"],
                         "2026-12-07T06:49:59Z")
        self.assertAlmostEqual(record["chain"]["age_seconds"], 151.0, places=0)
        window = record["chain"]["blocks_window"]
        self.assertEqual(window["calibration"], "ok")
        self.assertEqual(window["pow_count"], 65)
        self.assertEqual(window["pos_count"], 55)
        fork = record["fork"]
        self.assertEqual(fork["count"], 25)
        self.assertAlmostEqual(fork["fork_share_pct"], 10.51, places=1)
        self.assertEqual(fork["lag_blocks"], 1)
        self.assertEqual(fork["alt_blocks_count"], 135)
        self.assertEqual(fork["endpoint_rows_spike"], 115)
        self.assertEqual(fork["alt_count_gap"], 20)
        self.assertTrue(fork["alt_count_gap_open"])
        self.assertEqual(record["mempool"]["depth"], 3)
        self.assertEqual(record["readiness"]["version_status"], "behind")
        self.assertEqual(record["readiness"]["builds_behind"], 9)
        self.assertEqual(record["staking"]["status"], "est")
        # Homepage tx count (6,152,341) disagrees with get_info tx_count
        # (2,216,492): an open question, shown, not hidden.
        self.assertTrue(record["staking"]["tx_count_mismatch_open"])
        self.assertTrue(any("behind" in m for _, m in record["alerts"]))

    def test_banned_fields_never_in_record(self):
        record = spike_round()
        dump = json.dumps(record)
        self.assertNotIn("block_tself_size", dump)
        self.assertNotIn("transactions_volume_per_day", dump)
        self.assertNotIn('"mi":', dump)
        self.assertNotIn("2.2.1.506", dump)
        self.assertNotIn("/tags", dump)
        self.assertNotIn("reorg", dump)

    def test_get_info_dead_degrades_gracefully(self):
        mapping = spike_mapping()
        mapping[(GET_INFO_URL, None)] = (
            500, b"boom", None, {})
        raw = collect_round(make_fake(mapping), fetched_utc=FETCHED_UTC)
        self.assertEqual(raw["feeds"]["get_info"]["status"], "error")
        self.assertEqual(raw["feeds"]["blocks"]["status"], "error")
        self.assertEqual(raw["feeds"]["alt"]["status"], "error")
        self.assertEqual(raw["feeds"]["github"]["status"], "ok")
        record = build_round(raw)
        self.assertIsNone(record["chain"])
        self.assertIsNone(record["readiness"])


class TestCliAndStore(unittest.TestCase):
    def test_check_exit_2_on_daemon_behind(self):
        from zano_chain_health_monitor import cli
        with tempfile.TemporaryDirectory() as tmp:
            raw = collect_round(make_fake(spike_mapping()), fetched_utc=FETCHED_UTC)
            with mock.patch.object(cli, "collect_round", return_value=raw):
                self.assertEqual(cli.main(["check", "--data-dir", tmp]), 2)
            self.assertEqual(len(load_history(tmp)), 1)

    def test_check_writes_report_html(self):
        from zano_chain_health_monitor import cli
        with tempfile.TemporaryDirectory() as tmp:
            raw = collect_round(make_fake(spike_mapping()), fetched_utc=FETCHED_UTC)
            with mock.patch.object(cli, "collect_round", return_value=raw):
                self.assertEqual(cli.main(["check", "--data-dir", tmp]), 2)
            html = open(os.path.join(tmp, "report.html"), encoding="utf-8").read()
            self.assertIn("10.5%", html)
            self.assertIn(FETCHED_UTC, html)

    def test_check_exit_0_when_no_alert(self):
        from zano_chain_health_monitor import cli
        mapping = spike_mapping(github_body="A routine release. No hard fork notes.")
        with tempfile.TemporaryDirectory() as tmp:
            raw = collect_round(make_fake(mapping), fetched_utc=FETCHED_UTC)
            with mock.patch.object(cli, "collect_round", return_value=raw):
                self.assertEqual(cli.main(["check", "--data-dir", tmp]), 0)

    def test_check_exit_2_when_one_feed_dead_no_alert(self):
        # Konten creator recheck note (c): a dead feed must not exit 0.
        # Daemon matches the latest release, so no alert fires; the only
        # reason for exit 2 is the dead pool feed.
        from zano_chain_health_monitor import cli
        mapping = spike_mapping(github_body="A routine release. No hard fork notes.")
        mapping[(POOL_URL, None)] = (200, FetchError("pool down"), None, {})
        with tempfile.TemporaryDirectory() as tmp:
            raw = collect_round(make_fake(mapping), fetched_utc=FETCHED_UTC)
            self.assertEqual(raw["feeds"]["pool"]["status"], "error")
            self.assertEqual(build_round(raw)["alerts"], [])
            with mock.patch.object(cli, "collect_round", return_value=raw):
                self.assertEqual(cli.main(["check", "--data-dir", tmp]), 2)
            self.assertEqual(len(load_history(tmp)), 1)

    def test_check_exit_1_when_all_feeds_dead(self):
        from zano_chain_health_monitor import cli
        raw = {"fetched_utc": FETCHED_UTC,
               "feeds": {name: {"status": "error", "error": "boom", "http_status": None,
                                "attempts": 6, "source_timestamp": None}
                         for name in ("get_info", "blocks", "alt", "pool",
                                      "github", "homepage")}}
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(cli, "collect_round", return_value=raw):
                self.assertEqual(cli.main(["check", "--data-dir", tmp]), 1)

    def test_history_append_load_and_report(self):
        first = spike_round()
        second = spike_round(fetched_utc="2026-12-07T07:02:30Z")
        with tempfile.TemporaryDirectory() as tmp:
            save_round(tmp, first)
            save_round(tmp, second)
            rows = load_history(tmp)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["fetched_utc"], FETCHED_UTC)
            self.assertAlmostEqual(rows[0]["fork"]["fork_share_pct"], 10.51, places=1)
            html = render_report(rows)
            self.assertIn("10.5%", html)
            self.assertIn("fork share", html)
            self.assertIn("<svg", html)

    def test_version(self):
        self.assertEqual(__version__, "0.1.0")


class TestDocsNoDashes(unittest.TestCase):
    def test_no_em_dash_or_en_dash_in_docs(self):
        for name in ("README.md", "VERIFIKASI.md", "CHANGELOG.md"):
            path = os.path.join(PROJECT_ROOT, name)
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            self.assertNotIn("\u2014", text, name)
            self.assertNotIn("\u2013", text, name)


if __name__ == "__main__":
    unittest.main()
