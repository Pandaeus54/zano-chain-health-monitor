# Verifikasi

Dokumen ini mencatat bagaimana setiap angka dalam monitor ini diverifikasi,
apa yang TIDAK bisa diverifikasi, dan di mana letak koreksi terhadap laporan
spike. Semua angka di sini dihitung ulang dengan tangan dari snapshot mentah,
bukan disalin dari output program.

## Status

- Versi: 0.1.0
- Unit test: 46/46 lulus (0,411 detik, mocked fetch + fixture spike)
- Ronde live: 8 (2026-12-07 07:10:16Z, 07:14:32Z, 07:15:50Z, 07:17:09Z, 07:18:23Z, 07:20:56Z, 07:23:20Z, 07:48:07Z)

## 1. Spike dan koreksi terhadapnya

Spike: `~/workspace/zano-quest/chain-health-monitor-spike/SPIKE-RESULT.md`,
tiga ronde probe pada 2026-12-07 06:52:08-06:52:32Z (ronde 1),
07:02:xxZ (ronde 2), dan 07:20:xxZ (ronde 3).

Dua konversi waktu dalam laporan spike ternyata SALAH, dan monitor ini
memakai angka yang benar:

1. Spike menulis `last_block_timestamp` 1796627190 = 06:46:30Z. Yang benar:
   1796627190 = **07:06:30Z**. Timestamp itu adalah timestamp konsensus
   PoS yang digeser maju (pos_block_ts_shift_vs_actual = 991 detik):
   blok tip sebenarnya diproduksi pada 06:50:00Z (actual_timestamp
   1796626199). Karena itu `last_block_timestamp` TIDAK boleh dipakai
   sebagai umur sumber get_info: ia bisa berada ~16 menit di masa depan.
   Monitor memakai timestamp aktual blok tip dari jendela blok sebagai
   umur sumber get_info, dan hanya jatuh kembali ke
   `last_block_timestamp` (dengan catatan) bila jendela blok mati.
2. Spike menulis umur ketiga transaksi mempool "21,5 / 20,6 / 21,5 menit".
   Yang benar pada saat fetch (06:52:20Z): transaksi-transaksi itu
   bertimestamp 06:50:09-06:51:05Z, jadi umurnya **~1-2 menit**, bukan
   ~21 menit. Monitor menghitung umur pada saat fetch dari fetched_utc.

Kedua koreksi ini diverifikasi dari snapshot mentah ronde 1, bukan dari
teks laporan spike.

## 2. Kalibrasi tipe blok PoW/PoS

Jenis blok: 0 = PoS, 1 = PoW. Kalibrasi memakai dua jangkar dari get_info:

- Blok pada `last_pow_timestamp` harus bertipe 1.
- Blok pada `last_pos_timestamp` dikurangi shift harus bertipe 0.
- Blok tip harus cocok dengan jangkar yang membuat blok terakhir
  (bila `last_block_timestamp == last_pos_timestamp`, tip adalah PoS
  dan timestamp-nya di jendela adalah nilai aktual).

Ronde 1 spike: jendela 120 blok (tinggi 3935722-3935841, rentang 96,77
menit): PoW 65 (54,2%), PoS 55 (45,8%), laju 1,24 blok/menit, blok kosong
92 (76,7%), total biaya 0,99 ZANO. Bila kalibrasi gagal, split dilaporkan
UNKNOWN.

Koreksi kalibrasi (parent review, ronde 4-5): jangkar dicocokkan per
timestamp dengan "ada blok bertipe yang diharapkan pada timestamp itu",
bukan blok pertama pada timestamp itu. Dua blok bisa berbagi satu detik:
ronde 4 (07:17:09Z) timestamp 1796627686 memegang tip PoW (tinggi
3935879, tipe "1") DAN sebuah blok PoS (tinggi 3935878, tipe "0");
lookup blok-pertama memilih yang PoS dan kalibrasi gagal secara salah
(split UNKNOWN, sesuai spesifikasi: jangan ditebak). Perbaikan: lookup
per timestamp mengembalikan list dan jangkar lolos bila ada blok
bertipe yang diharapkan; ditambah 2 test regresi (kasus tabrakan
lolos, jangkar hilang tetap gagal). Ronde 5 memverifikasi fix live:
split PoW 64 (53,3%) / PoS 56 (46,7%).

## 3. Alt blocks dan fork share

Ronde 1 spike: 115 baris alt dalam 14,81 jam = 7,8 alt/jam; fork share
11,9%; 96,5% alt adalah PoS; lag alt terbaru 1 blok. 25 alt terbaru
(dihitung ulang dari fixture): rentang 2,86 jam, laju 8,74 alt/jam,
fork share 10,51%, alt PoS 92,0%, lag 1 blok.

Endpoint alt mengembalikan 115 baris sedangkan `alt_blocks_count` dari
get_info adalah 135: selisih 20 blok adalah pertanyaan terbuka, ditampilkan
di setiap ronde, bukan disembunyikan. Umur alt memakai `actual_timestamp`,
bukan `timestamp` yang digeser.

Reorg depth dan titik fork eksak TIDAK bisa dihitung: alt tidak membawa
prev_id. Monitor hanya melaporkan laju alt, fork share, dan lag.

## 4. Field yang tidak pernah dipakai

- `block_tself_size` / `size`: selalu "0".
- `transactions_volume_per_day`: selalu 0.
- Field `mi` di get_info: artinya belum terverifikasi.
- Endpoint GitHub `/tags`: hanya mencantumkan tag lama (terbaru v2.2.0.490);
  hanya `/releases/latest` yang dipakai.
- docs.zano.org tidak diambil (urllib gagal total dari VM ini) dan string
  versi docs "2.2.1.506" tidak pernah ditampilkan; satu-satunya klaim docs
  yang dipakai: halaman getinfo resmi belum mendokumentasikan field `version`.

## 5. Fork readiness

Ronde 1 spike: daemon explorer `2.2.3.600[e53cc8b]` vs rilis terbaru
GitHub `2.2.3.609` (16 Nov 2026): 9 build di belakang. Array
`is_hardfok_active` berisi 8 nilai true: stub #0 + HF1-HF7. HF8 tidak ada
di array; bodi rilis terbaru menyebut "upcoming HF8"; activation height
belum diumumkan (by design, hard-fork booster).

## 6. Staking (estimasi saja)

Kartu homepage explorer ronde 3: Staked 11.335.714,24 ZANO (72,98%),
APY 2,3183%. Panel ini hanya "est": batas (0 < staked < total coins,
0 < pct < 100, 0 < APY < 20) dan lompatan antar ronde di atas 2% membuat
panel menjadi "unstable". Cross-check ZanoStats yang diminta spike
kondisi 11 TIDAK bisa diimplementasikan dari endpoint terverifikasi
(headline ZanoStats tidak membawa field staking; scrape homepage
ZanoStats tidak terverifikasi di spike), jadi panel tetap est dengan
konsistensi antar ronde + batas, dan hanya naik ke "live" setelah
beberapa ronde konsisten.

Lompatan terbesar sejauh ini di ronde 6 (konten creator recheck):
11.501.938,46 ke 11.548.537,19 ZANO, +0,4051% dalam 2,5 menit.
Masih di bawah ambang 2%, jadi panel tetap est, tapi angka ini bergerak
cepat persis seperti peringatan spike kondisi 11: panel est tidak boleh
dibaca sebagai nilai live.

Ronde 8 membuktikan peringatan itu: est melonjak +2,29% dalam satu
ronde (11.548.537,93 ke 11.812.615,24 ZANO), melewati ambang 2%, dan
panel berubah status menjadi "unstable". Ini perilaku yang dirancang,
bukan cacat: panel staking memang hanya estimasi dari kartu homepage
tanpa timestamp sumber, dan lompatan di atas 2% menandainya tidak
stabil sampai beberapa ronde konsisten kembali.

Pertanyaan terbuka: `tx_count` get_info (2.216.492) vs kartu Transactions
homepage (6.152.341). Keduanya ditampilkan dengan label masing-masing;
`tx_count` get_info tidak pernah disajikan sebagai total transaksi.

## 7. Ronde live

Delapan ronde live, 2026-12-07 07:10:16Z, 07:14:32Z, 07:15:50Z, 07:17:09Z,
07:18:23Z, 07:20:56Z, 07:23:20Z, 07:48:07Z. Semua feed hidup di ronde 1,
3, 4, 5, 6, 7, 8; ronde 2 mempool sempat tercatat DEAD karena bug
parser (lihat bawah).

Ronde 1 (07:10:16Z): height 3.935.875 (tip 3.935.874), hashrate 259,9
GH/s, total coins 15.532.660,07 ZANO, tx/hari 1123, pool size 2. Jendela
120 blok (91,6 mnt): laju 1,31 blok/mnt, split PoW 65 (54,2%) / PoS 55
(45,8%), blok kosong 94 (78,3%), user tx/blok 0,82, fee 0,98 ZANO. Fork:
25 alt dalam 2,75 jam (9,09/jam), fork share 10,37%, lag 24 blok, alt
PoS 92,0%. Alt count get_info 137 vs baris endpoint spike 115, gap 22.
Mempool 2 tx, umur tertua 6 dtk, fee 0,01-0,01 ZANO. Readiness: daemon
2.2.3.600 vs 2.2.3.609, 9 build di belakang. Staking est: 11.492.615,18
(73,99%), APY 2,2867%. Alert: 1 (daemon behind). Exit 2.

Ronde 2 (07:14:32Z): height 3.935.877, hashrate 263,3 GH/s, total
coins 15.532.662,04, tx/hari 1126, pool size 0. Jendela 120 blok (96,7
mnt): laju 1,24, split 65/55, kosong 94 (78,3%), user tx/blok 0,83, fee
1,00 ZANO. Fork: 25 alt dalam 2,90 jam (8,63/jam), fork share 10,38%,
lag 1, alt PoS 92,0%. Gap 23 (138 vs 115). Mempool: tercatat DEAD,
"pool payload missing result.txs" (bug, lihat bawah). Staking est:
11.495.723,17 (74,01%), APY 2,2861%, lompat +0,027% dari ronde 1.
Alert: 1. Exit 2.

Ronde 3 (07:15:50Z): height 3.935.879, hashrate 268,2 GH/s, total
coins 15.532.664,04, tx/hari 1126, pool size 0. Jendela 120 blok (95,6
mnt): laju 1,26, split PoW 64 (53,3%) / PoS 56 (46,7%), kosong 94
(78,3%), user tx/blok 0,83, fee 1,00 ZANO. Fork: 25 alt dalam 2,90 jam
(8,63/jam), fork share 10,28%, lag 3, alt PoS 92,0%. Gap 23. Mempool:
KOSONG (0 tx), fix terverifikasi live. Staking est: 11.501.937,72
(74,05%), APY 2,2848%, lompat +0,054% dari ronde 2. Alert: 1. Exit 2.

Ronde 4 (07:17:09Z, parent verification): height 3.935.880 (tip
3.935.879), hashrate 268,6 GH/s, total coins 15.532.665,04, tx/hari
1125, pool size 1. Jendela 120 blok (94,8 mnt): laju 1,27, split
UNKNOWN (kalibrasi gagal: dua blok berbagi timestamp 1796627686,
lihat §2), kosong 94 (78,3%), user tx/blok 0,83, fee 1,00 ZANO. Fork:
25 alt dalam 2,90 jam (8,63/jam), fork share 10,2%, lag 4, alt PoS
92,0%. Gap 23 (138 vs 115). Mempool 1 tx, umur tertua 29 dtk, fee
0,01 ZANO. Staking est: 11.501.938,46 (74,05%), APY 2,2848%. Alert:
1. Exit 2.

Ronde 5 (07:18:23Z, parent verification setelah fix kalibrasi): height
3.935.880, jendela 120 blok yang sama (tidak ada blok baru di antara
ronde 4-5). Split kembali PoW 64 (53,3%) / PoS 56 (46,7%): fix
terverifikasi live. Semua angka lain sama dengan ronde 4, kecuali
mempool 1 tx umur tertua 103 dtk. Alert: 1. Exit 2.

Ronde 6 (07:20:56Z, konten creator recheck): height 3.935.881 (tip
3.935.880), hashrate 268,6 GH/s, total coins 15.532.666,03, tx/hari
1126, pool size 0. Jendela 120 blok baru: split PoW 63 (52,5%) / PoS 57
(47,5%), kalibrasi ok, kosong 93 (77,5%), user tx/blok 0,84, fee 1,01
ZANO. Fork: 25 alt dalam 2,98 jam (8,38/jam), fork share 10,2452%,
lag 1, alt PoS 92,0%. Gap 24 (139 vs 115). Mempool: KOSONG (0 tx).
Staking est: 11.548.537,19 (74,35%), APY 2,2756%, lompat +0,4051%
dari ronde 5 (lihat §6). GitHub rate limit tersisa 50. Alert: 1.
Exit 2.

Ronde 7 (07:23:20Z, parent verification setelah fix exit code): height
3.935.882 (tip 3.935.881), hashrate 266,0 GH/s, total coins
15.532.667,03, tx/hari 1126, pool size 1. Jendela 120 blok (94,6 mnt):
laju 1,27, split PoW 63 (52,5%) / PoS 57 (47,5%), kosong 94 (78,3%),
user tx/blok 0,82, fee 0,98 ZANO. Fork: 25 alt dalam 2,98 jam
(8,38/jam), fork share 9,9%, lag 2, alt PoS 92,0%. Gap 24 (139 vs
115). Mempool 1 tx, umur tertua 95 dtk, fee 0,01 ZANO. Staking est:
11.548.537,93 (74,35%), APY 2,2756%, lompat ~0% dari ronde 6.
GitHub rate limit tersisa 54. Alert: 1 (daemon behind). Exit 2,
semua feed live: exit code kini konsisten dengan README.

Ronde 8 (07:48:07Z, recheck sebelum publish): height 3.935.911 (tip
3.935.910), hashrate 268,1 GH/s, total coins 15.532.695,91, tx/hari
1118, pool size 4. Jendela 120 blok (95,8 mnt): laju 1,25, split PoW
60 (50,0%) / PoS 60 (50,0%), kosong 95 (79,2%), user tx/blok 0,45,
fee 0,54 ZANO. Fork: 25 alt dalam 2,49 jam (10,04/jam), fork share
11,8%, lag 1, alt PoS 92,0%. Gap 29 (144 vs 115), naik dari 24.
Mempool 4 tx, umur tertua 76 dtk, fee 0,01 ZANO. Staking est:
11.812.615,24 (76,05%), APY 2,2247%, lompat +2,29% dari ronde 7:
panel berubah status menjadi "unstable" (lihat §6). GitHub rate
limit tersisa 55. Alert: 1 (daemon behind). Exit 2.

Hitung ulang tangan (dari record tersimpan): fork share ronde 1 10,37%
(25/(25+216,15)), ronde 2 10,38%, ronde 3 10,28%, ronde 4-5 10,2%
(25/(25+221)), ronde 6 10,2452% (25/(25+219,02)), ronde 7 9,9%
(25/(25+227)), ronde 8 11,8% (25/(25+187)), semuanya cocok dengan
nilai tercatat. Split 65+55=120 (ronde 1-2), 64+56=120 (ronde 3, 5),
63+57=120 (ronde 6-7), 60+60=120 (ronde 8). Empty 94/120=78,33%
(ronde 1-5, 7), 93/120=77,5% (ronde 6), 95/120=79,17% (ronde 8).
Lompat staking antar ronde 0,027%, 0,054%, ~0%, ~0%, 0,4051%, ~0%,
2,29%, di bawah ambang 2% kecuali ronde 8. Pertumbuhan height ronde
1 ke 8: +36 blok dalam 37,9 menit.

Empat bug ditemukan saat ronde live dan diperbaiki sebelum dokumen ini
ditulis:

1. Pool kosong tercatat DEAD di ronde 2. Penyebab: API mengembalikan
   {"result": {"status": "OK"}} tanpa kunci txs saat pool kosong
   (diverifikasi langsung 2026-12-07, tx_pool_size 0). Parser lama
   mewajibkan txs. Perbaikan: txs yang hilang dibaca sebagai list
   kosong; ditambah 2 test. Ronde 3 memverifikasi: pool ok, mempool
   kosong. Record ronde 2 dibiarkan apa adanya (append-only, jujur
   terhadap yang terjadi).
2. `check` tidak menulis data/report.html (hanya `report` yang
   menulis). README menjanjikan check menulis report.html. Perbaikan:
   cmd_check kini menulis ulang report.html dari history setelah
   menyimpan ronde; ditambah 1 test. Report.html kini sinkron dengan
   ronde 7.
4. Exit code tidak cocok dengan README (catatan recheck konten creator):
   README bilang exit 0 berarti "all live, no alert", tapi `cmd_check`
   mengembalikan 0 bila ada feed mati selama tidak ada alert (hanya
   `ok_feeds == 0` yang jadi exit 1). Perbaikan: feed mati ikut memicu
   exit 2 (alert), sesuai README; exit 0 kini benar-benar berarti
   semua feed live tanpa alert; exit 1 tetap untuk semua feed mati.
   Docstring cli.py diperbarui, ditambah 1 test regresi
   (`test_check_exit_2_when_one_feed_dead_no_alert`); test regresi
   itulah yang memverifikasi fix ini, bukan ronde live (ronde 7
   semua feed live, exit 2 karena alert daemon-behind, perilaku lama
   pun sama).

Catatan: saat menyelidiki bug pool, probe curl awal memakai URL tanpa
prefix /api/ dan mendapat 404 HTML dari frontend Next.js. Itu kesalahan
probe, bukan monitor: URL benar adalah explorer.zano.org/api/... seperti
di spike, dan monitor memang memakai prefix itu.

## 8. Cara menjalankan ulang verifikasi

    python3 -m unittest discover -s tests -v

Semua test memakai mocked fetch atau fixture spike; tidak ada jaringan
langsung dalam test.
