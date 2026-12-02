#!/usr/bin/env python3
"""Pengelola pool gambar berita NusaTrance.

Aturan Muhammad — gabungan 21 Nov 2026 05:19 + 05:25:
  HEADLINE (8 di atas): WAJIB gambar BARU tiap edisi, tanpa reuse.
  SKOR VIRAL 8-10: WAJIB gambar baru — berlaku untuk SEMUA berita skor 8-10,
    bukan cuma headline. Bila sehari ada 20 berita skor 8-10, semuanya wajib
    gambar baru sesuai judulnya masing-masing, walau cuma 8 jadi headline.
    (Lewati pool DAN lewati gambar ex-headline.)
  NON-HEADLINE skor <8 (atau tanpa skor), urutan reuse:
    (a) slug PERNAH jadi headline -> pakai gambar headline lamanya (by_slug).
        Gambar milik berita itu sendiri, TANPA kadaluarsa.
    (b) pool kata kunci sama -> pilih yang TERSEGAR (umur < 7 hari diutamakan).
    (c) bila tidak ada yang segar tapi ada gambar pool lama yang masih
        relevan -> PAKAI itu daripada generate.
    (d) bila tidak ada yang cocok -> GENERATE 1 gambar baru + MASUK POOL.
  Semua gambar baru hasil generate (termasuk dari berita skor 8-10)
  MASUK POOL.
  POOL TIDAK PERNAH DIHAPUS. Append-only, terus membesar — tidak ada
  cleanup/penghapusan entri. 7 hari adalah preferensi KESEGARAN untuk reuse
  kontinuitas cerita yang sama, BUKAN kadaluarsa penghapusan.
  Gambar direferensi sebagai URL raw.githubusercontent.com, BUKAN base64.

Skor viral: tiap item data-berita.json punya field 'score' 0-10
(dampak + kebaruan + ketertarikan publik; dari penilaian kandidat langkah 1
pipeline). Item tanpa skor diperlakukan sebagai skor <8.

File:
  pool-gambar.json : {"keywords": {KW: {"aliases": [...], "images":
                    [{file, source_slug, first_used, last_used}]}},
                    "by_slug": {slug: {file, title, first_used}}}
  img/pool/       : file gambar (JPG portrait 720x1280, sama seperti headline)

Dipakai pipeline tiap edisi (cron carousel pagi/malam):
  python3 pool_gambar.py seed --data data-berita.json --date 2026-11-20
      # ekstrak gambar base64 8 headline edisi itu -> img/pool/<slug>.jpg,
      # daftarkan by_slug + entri kata kunci seed (first_used = tgl edisi).
  python3 pool_gambar.py resolve --slug S --title "Judul" [--score N]
      [--keyword KW]
      # cetak JSON: {source: ex-headline|pool|pool-lama|new, file, url,
      #             keyword, note}
  python3 pool_gambar.py register --keyword KW --file F.jpg --slug S
      # daftarkan gambar baru ke pool (APPEND ke daftar gambar keyword itu,
      # tidak mengganti/menghapus yang lama).
  python3 pool_gambar.py backfill --data data-berita.json [--date ...]
      # isi field img semua item kategori dari ex-headline / pool / pool-lama;
      # headline TIDAK disentuh (gambar barunya sudah ada di data).
      # Item 'new' dibiarkan img-nya apa adanya (kosong) dan dilaporkan
      # sebagai menunggu generate edisi berjalan.
  python3 pool_gambar.py table --data data-berita.json
      # tabel dry-run: slug -> sumber gambar + kata kunci (tanpa menulis).
  python3 pool_gambar.py stats
      # ukuran pool: total gambar, per kata kunci, terlama/terbaru.
"""
import argparse
import base64
import json
import os
import re
import sys
from datetime import date, datetime

REPO = os.path.dirname(os.path.abspath(__file__))
POOL_JSON = os.path.join(REPO, "pool-gambar.json")
IMG_DIR = os.path.join(REPO, "img", "pool")
RAW_BASE = ("https://raw.githubusercontent.com/DzeusSxMonstera/"
            "nusatrance-data/main/img/pool")
FRESH_DAYS = 7
HIGH_SCORE = 8

# Kata kunci kanonis -> alias yang dicocokkan di judul (lowercase).
# Alias dibuat SPESIFIK supaya gambarnya benar-benar cocok dengan topik.
# Nama orang saja TIDAK dipakai bila gambarnya tentang peristiwa tertentu
# (mis. "Prabowo" tidak masuk: gambar Prabowo-Xi adalah soal KTT/investasi).
KEYWORD_ALIASES = {
    "UMP": ["ump", "upah minimum"],
    "Prabowo-Xi": ["prabowo-xi", "prabowo xi", "investasi china", "ri-china"],
    "Trilateral": ["trilateral", "trump xi putin"],
    "Mongolia": ["mongolia"],
    "Emas": ["emas antam", "harga emas", "emas"],
    "Gunung": ["gunung", "erupsi", "karangetang"],
    "Siklon": ["siklon", "gelombang"],
    "Makar": ["makar", "dugaan makar", "gelar perkara"],
    "Myanmar": ["myanmar", "rohingya", "icj"],
    "IHSG": ["ihsg"],
    "Bitcoin": ["bitcoin", "kripto", "btc"],
    "Google": ["google", "youtube", "kanal youtube", "komdigi"],
    "Ladaku": ["ladaku"],
    "DPR": ["dpr", "dewan perwakilan rakyat"],
    "Timnas": ["timnas", "garuda muda", "timnas u-17", "timnas u17",
               "piala asia"],
    "BNPB": ["bnpb"],
    "Banjir": ["banjir", "longsor"],
    "Gempa": ["gempa"],
    "Kebakaran": ["kebakaran"],
    "Konser": ["konser", "guns n' roses", "gbk"],
    "Persib": ["persib"],
    "Menkes": ["menkes", "dirjen who", "kandidat dirjen"],
    "CKG": ["ckg", "cek kesehatan gratis", "kesehatan gratis"],
    "TBC": ["tbc", "tuberkulosis"],
    "MBG": ["mbg", "makan bergizi gratis"],
    "Diabetes": ["diabetes"],
    "Perpusnas": ["perpusnas", "manuskrip"],
    "Bunaken": ["bunaken"],
    "Topeng": ["topeng"],
    "Webb": ["webb", "james webb", "teleskop webb"],
    "Chip": ["chip merah putih", "e-paspor", "e paspor"],
    "Nuklir": ["nuklir", "smr", "reaktor"],
    "Anthropic": ["anthropic"],
    "5G": ["5g", "xlsmart"],
    "Pegasus": ["pegasus"],
    "MPR": ["mpr"],
    "Oppo": ["oppo", "find x10"],
    "Meteor": ["meteor", "leonid", "hujan meteor"],
    "Benteng Culture Fest": ["benteng culture fest"],
    "Palma": ["palma", "duta palma", "sawit"],
    "BPOM": ["bpom", "obat ilegal"],
    "Badminton": ["badminton", "hong kong open"],
    "Sjafrie": ["sjafrie", "panglima tni", "menhan"],
    "Perampasan Aset": ["perampasan aset", "uu perampasan aset", "icw"],
    "Film": ["film", "menang untuk kalah"],
    "BMKG": ["bmkg"],
    "KA Siantar": ["ka siantar", "siantar ekspres"],
    "Aqeela": ["aqeela", "sctv awards"],
}


def today_iso(d=None):
    return (d or date.today()).isoformat()


def parse_date(s):
    return datetime.strptime(s, "%Y-%m-%d").date()


def age_days(first_used, today):
    try:
        return (parse_date(today) - parse_date(first_used)).days
    except Exception:
        return 999


def load_pool():
    if not os.path.exists(POOL_JSON):
        return {"generated": "", "repo": "DzeusSxMonstera/nusatrance-data",
                "branch": "main", "img_dir": "img/pool",
                "fresh_days": FRESH_DAYS, "append_only": True,
                "keywords": {}, "by_slug": {}}
    return json.load(open(POOL_JSON))


def save_pool(pool):
    pool["generated"] = (datetime.now().isoformat(timespec="seconds"))
    with open(POOL_JSON, "w") as f:
        json.dump(pool, f, ensure_ascii=False, indent=2)


def url_for(filename):
    return "%s/%s" % (RAW_BASE, filename)


def extract_keyword(title, slug=""):
    """Cari kata kunci kanonis dari judul (lalu slug bila judul tak cocok).
    Cocokkan alias terpanjang dulu.
    Kembalikan (keyword, alias) atau (None, None)."""
    for text in (title, (slug or "").replace("-", " ")):
        t = " " + re.sub(r"\s+", " ", (text or "").lower()) + " "
        t = t.replace("–", "-").replace("—", "-")
        # Topik UTAMA = alias yang muncul PALING AWAL di judul
        # (bukan alias terpanjang: "IHSG ... Emas Antam" itu soal IHSG,
        # bukan soal emas). Seri bila posisi sama: alias terpanjang menang.
        best = None  # (posisi, -panjang, keyword, alias)
        for kw, aliases in KEYWORD_ALIASES.items():
            for al in aliases:
                m = re.search(r"(?<!\w)" + re.escape(al) + r"(?!\w)", t)
                if m and (best is None or m.start() < best[0]
                          or (m.start() == best[0]
                              and len(al) > -best[1])):
                    best = (m.start(), -len(al), kw, al)
        if best:
            return best[2], best[3]
    return None, None


def _freshest(images, today):
    """Gambar pool ter-SEGAR (first_used terbaru). Kembalikan (entri, umur)."""
    best, best_age = None, None
    for ent in images or []:
        age = age_days(ent.get("first_used", "2000-01-01"), today)
        if best is None or age < best_age:
            best, best_age = ent, age
    return best, best_age


def resolve(pool, slug, title, category="", today=None, keyword=None,
            score=None):
    """Putuskan sumber gambar satu berita non-headline.
    Kembalikan dict {source, file, url, keyword, note}.
    source: ex-headline | pool (segar <7h) | pool-lama (>=7h, cek relevansi)
            | new (wajib generate)."""
    today = today or today_iso()
    slug = (slug or "").strip()
    try:
        sc = float(score) if score is not None else None
    except (TypeError, ValueError):
        sc = None
    if sc is not None and sc >= HIGH_SCORE:
        return {"source": "new", "file": None, "url": None,
                "keyword": keyword, "note": "skor %.0f >= 8: wajib baru" % sc}
    if slug and slug in pool.get("by_slug", {}):
        ent = pool["by_slug"][slug]
        return {"source": "ex-headline", "file": ent["file"],
                "url": url_for(ent["file"]), "keyword": None,
                "note": "slug pernah jadi headline"}
    kw = keyword
    if not kw:
        kw, _al = extract_keyword(title, slug)
    if kw and kw in pool.get("keywords", {}):
        ent, age = _freshest(pool["keywords"][kw].get("images", []), today)
        if ent:
            if age < FRESH_DAYS:
                return {"source": "pool", "file": ent["file"],
                        "url": url_for(ent["file"]), "keyword": kw,
                        "note": "pool umur %d hari" % age}
            return {"source": "pool-lama", "file": ent["file"],
                    "url": url_for(ent["file"]), "keyword": kw,
                    "note": "pool lama (%d hari) — cek relevansi" % age}
    return {"source": "new", "file": None, "url": None, "keyword": kw,
            "note": "belum ada di pool" if kw else "kata kunci tak dikenal"}


def register_pool(pool, keyword, filename, source_slug, today=None):
    """APPEND gambar baru ke daftar gambar kata kunci (tidak mengganti /
    menghapus yang lama — pool append-only)."""
    today = today or today_iso()
    kw = pool.setdefault("keywords", {})
    ent = kw.setdefault(keyword, {"aliases": KEYWORD_ALIASES.get(
        keyword, [keyword.lower()]), "images": []})
    for im in ent["images"]:  # idempotent: file sama tidak didobel
        if im["file"] == filename:
            im["last_used"] = today
            return ent
    ent["images"].append({
        "file": filename,
        "source_slug": source_slug or "",
        "first_used": today,
        "last_used": today,
    })
    return ent


def register_headline(pool, slug, title, filename, today=None):
    """Simpan gambar headline per slug (tanpa kadaluarsa)."""
    today = today or today_iso()
    pool.setdefault("by_slug", {})[slug] = {
        "file": filename, "title": title or "", "first_used": today}
    return pool["by_slug"][slug]


def seed_from_data(data_path, today=None):
    """Ekstrak 8 gambar base64 headline -> img/pool/<slug>.jpg, daftarkan
    by_slug + entri kata kunci seed (first_used = tanggal edisi).
    PERBAIKAN 2 Des 2026: builder baru menyimpan file pool + URL (tanpa
    base64) — headline ber-img URL pool juga didaftarkan (bila file ada)."""
    today = today or today_iso()
    pool = load_pool()
    d = json.load(open(data_path))
    os.makedirs(IMG_DIR, exist_ok=True)
    done = []
    for h in d.get("headlines", []):
        slug = (h.get("slug") or "").strip()
        img = h.get("img") or ""
        if not slug:
            continue
        if img.startswith("data:image/jpeg;base64,"):
            raw = base64.b64decode(img.split(",", 1)[1])
            fn = "%s.jpg" % slug
            with open(os.path.join(IMG_DIR, fn), "wb") as f:
                f.write(raw)
        elif img.startswith(RAW_BASE + "/"):
            fn = img.rsplit("/", 1)[-1]
            if not fn.endswith(".jpg"):
                continue
            if not os.path.exists(os.path.join(IMG_DIR, fn)):
                continue
        else:
            continue
        if slug not in pool.get("by_slug", {}):
            register_headline(pool, slug, h.get("title") or "", fn, today)
        kw, _al = extract_keyword(h.get("title") or "", slug)
        if kw:
            register_pool(pool, kw, fn, slug, today)
        done.append((slug, kw))
    save_pool(pool)
    return pool, done


def backfill(data_path, today=None, write=True):
    """Isi field img item kategori dari ex-headline / pool / pool-lama.
    Headline TIDAK disentuh. Kembalikan (data, rows, stats) — rows: (slug,
    cat, source, keyword, url). Item 'new' dibiarkan img-nya apa adanya."""
    today = today or today_iso()
    pool = load_pool()
    d = json.load(open(data_path))
    rows, stats = [], {"ex-headline": 0, "pool": 0, "pool-lama": 0, "new": 0,
                       "total": 0}
    for cat, lst in (d.get("categories") or {}).items():
        for it in lst:
            stats["total"] += 1
            slug = (it.get("slug") or "").strip()
            r = resolve(pool, slug, it.get("title") or "", cat, today,
                        score=it.get("score"))
            stats[r["source"]] += 1
            if r["source"] in ("ex-headline", "pool", "pool-lama"):
                it["img"] = r["url"]
                if r["source"] in ("pool", "pool-lama") and r.get("keyword"):
                    ent, _age = _freshest(
                        pool["keywords"][r["keyword"]].get("images", []),
                        today)
                    if ent:
                        ent["last_used"] = today
            rows.append((slug, cat, r["source"], r.get("keyword") or "-",
                         r.get("url") or ""))
    if write:
        save_pool(pool)
        with open(data_path, "w") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
    return d, rows, stats


def cmd_seed(a):
    pool, done = seed_from_data(a.data, a.date or today_iso())
    for slug, kw in done:
        print("SEED %-45s keyword=%s" % (slug, kw or "-"))
    n_img = sum(len(v.get("images", []))
                for v in pool["keywords"].values())
    print("POOL: %d keyword, %d gambar pool, %d by_slug"
          % (len(pool["keywords"]), n_img, len(pool["by_slug"])))


def cmd_resolve(a):
    pool = load_pool()
    r = resolve(pool, a.slug, a.title, a.category or "",
                a.date or today_iso(), a.keyword, a.score)
    print(json.dumps(r, ensure_ascii=False, indent=2))


def cmd_register(a):
    pool = load_pool()
    ent = register_pool(pool, a.keyword, a.file, a.slug or "",
                        a.date or today_iso())
    save_pool(pool)
    print(json.dumps(ent, ensure_ascii=False, indent=2))


def cmd_backfill(a):
    d, rows, stats = backfill(a.data, a.date or today_iso())
    for slug, cat, src, kw, url in rows:
        print("%-12s %-45s %-11s %-16s %s" % (cat, slug, src, kw, url))
    print("TOTAL %d | ex-headline %d | pool %d | pool-lama %d | "
          "new (menunggu generate) %d"
          % (stats["total"], stats["ex-headline"], stats["pool"],
             stats["pool-lama"], stats["new"]))


def cmd_table(a):
    pool = load_pool()
    d = json.load(open(a.data))
    today = a.date or today_iso()
    print("== DRY-RUN (tanpa menulis) — %s ==" % today)
    n_empty = 0
    for cat, lst in (d.get("categories") or {}).items():
        for it in lst:
            r = resolve(pool, (it.get("slug") or "").strip(),
                        it.get("title") or "", cat, today,
                        score=it.get("score"))
            if r["source"] == "new":
                n_empty += 1
            print("%-12s %-45s %-11s %-16s %s" % (
                cat, (it.get("slug") or "")[:45], r["source"],
                r.get("keyword") or "-", r.get("url") or "(menunggu generate)"))
    print("item tanpa gambar bila ditulis sekarang: %d" % n_empty)


def cmd_stats(a):
    pool = load_pool()
    n_img = sum(len(v.get("images", []))
                for v in pool["keywords"].values())
    print("POOL (append-only, tidak pernah dihapus)")
    print("  kata kunci : %d" % len(pool["keywords"]))
    print("  gambar pool: %d" % n_img)
    print("  by_slug    : %d" % len(pool["by_slug"]))
    print("  file unik  : %d" % len({e["file"]
          for v in pool["keywords"].values() for e in v.get("images", [])}
          | {e["file"] for e in pool["by_slug"].values()}))
    for kw in sorted(pool["keywords"]):
        imgs = pool["keywords"][kw].get("images", [])
        dates = sorted(e.get("first_used", "") for e in imgs)
        print("  %-16s %2d gambar  %s .. %s" % (
            kw, len(imgs), dates[0] if dates else "-",
            dates[-1] if dates else "-"))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("seed"); p.add_argument("--data", required=True)
    p.add_argument("--date"); p.set_defaults(fn=cmd_seed)
    p = sub.add_parser("resolve"); p.add_argument("--slug", required=True)
    p.add_argument("--title", required=True); p.add_argument("--category", default="")
    p.add_argument("--keyword"); p.add_argument("--score", type=float)
    p.add_argument("--date"); p.set_defaults(fn=cmd_resolve)
    p = sub.add_parser("register"); p.add_argument("--keyword", required=True)
    p.add_argument("--file", required=True); p.add_argument("--slug", default="")
    p.add_argument("--date"); p.set_defaults(fn=cmd_register)
    p = sub.add_parser("backfill"); p.add_argument("--data", required=True)
    p.add_argument("--date"); p.set_defaults(fn=cmd_backfill)
    p = sub.add_parser("table"); p.add_argument("--data", required=True)
    p.add_argument("--date"); p.set_defaults(fn=cmd_table)
    p = sub.add_parser("stats"); p.set_defaults(fn=cmd_stats)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
