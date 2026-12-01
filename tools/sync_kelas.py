"""
Salin daftar soal dari halaman Kelas X dan Kelas XII sekolah ke kelas_x.json dan kelas_xii.json.
Dijalankan otomatis oleh GitHub Actions (lihat .github/workflows/sync-kelas-xii.yml).

Cara kerja:
- Ambil kelas_xii.html dari server sekolah.
- Setiap elemen dengan class "label" (mis. "Jam ke-1") dianggap judul bagian.
- Setiap link (<a href="https://...">) atau tombol dengan link di onclick
  dianggap soal, dan dimasukkan ke bagian terakhir di atasnya.
- Jika tidak ada soal yang ditemukan (mis. halaman error), file lama TIDAK diganti.
"""
import json
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser

# halaman sekolah -> file yang disimpan di repo
SOURCES = {
    "kelas_x.json": "https://l483x4m.smaksw.sch.id/kelas_x.html?key=AksesKhususGoogleSites2026",
    "kelas_xii.json": "https://l483x4m.smaksw.sch.id/kelas_xii.html?key=AksesKhususGoogleSites2026",
}
URL_IN_JS = re.compile(r"""['"](https?://[^'"]+)['"]""")
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class Parser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.sections = []
        self.depth = 0
        self.capture = None  # (kind, depth, data, textparts)
        self.skip_depth = None

    def current(self):
        if not self.sections:
            self.sections.append({"title": "Asesmen", "links": []})
        return self.sections[-1]

    def handle_starttag(self, tag, attrs):
        if tag in VOID:
            return
        self.depth += 1
        a = dict(attrs)
        if tag in ("script", "style") and self.skip_depth is None:
            self.skip_depth = self.depth
            return
        if self.capture is not None:
            return
        classes = (a.get("class") or "").split()
        if "label" in classes:
            self.capture = ("label", self.depth, None, [])
        elif tag == "a" and (a.get("href") or "").startswith(("http://", "https://")):
            self.capture = ("link", self.depth, a["href"], [])
        elif a.get("onclick"):
            m = URL_IN_JS.search(a["onclick"])
            if m:
                self.capture = ("link", self.depth, m.group(1), [])

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if self.skip_depth is not None and self.depth == self.skip_depth:
            self.skip_depth = None
        elif self.capture is not None and self.depth == self.capture[1]:
            kind, _, url, parts = self.capture
            text = " ".join(" ".join(parts).split())
            if kind == "label" and text:
                self.sections.append({"title": text, "links": []})
            elif kind == "link":
                self.current()["links"].append({"name": text or url, "url": url})
            self.capture = None
        self.depth -= 1

    def handle_data(self, data):
        if self.skip_depth is None and self.capture is not None:
            self.capture[3].append(data)


def parse(html):
    p = Parser()
    p.feed(html)
    return p.sections


# ---------------------------------------------------------------------------
# STATUS SOAL: apakah siswa benar-benar bisa membuka soal?
#   "terbuka" : soal bisa dibuka siapa saja
#   "privat"  : perlu login / perlu izin akses (Google minta masuk akun)
#   "ditutup" : Google Form tidak lagi menerima jawaban
#   "error"   : tidak bisa dicek (internet putus, alamat salah, dll.) -> status lama dipakai
# ---------------------------------------------------------------------------
LOGIN_HINTS = ("accounts.google.com", "servicelogin", "/signin")
# Pesan yang benar-benar tampil saat form DITUTUP (dicek di isi halaman).
# Catatan: kata "closedform" TIDAK dipakai di sini karena muncul juga di kode
# halaman form yang terbuka -> dulu bikin salah "ditutup". Redirect ke /closedform
# dicek terpisah lewat URL akhir.
CLOSED_MSG_HINTS = ("no longer accepting responses", "tidak lagi menerima tanggapan",
                    "tidak lagi menerima respons", "soal belum dibuka")
NEED_ACCESS_HINTS = ("you need access", "anda memerlukan akses", "request access", "minta akses",
                     "you need permission", "anda memerlukan izin")


# Peringatan bawaan Google (jangan dianggap "ada field password")
GOOGLE_PW_WARNINGS = (
    "never submit passwords through google forms",
    "jangan pernah mengirimkan sandi melalui google",
    "jangan pernah mengirim sandi",
)
# Label field yang menandakan soal digembok password (hanya untuk deteksi ADA/TIDAK)
PW_FIELD_HINTS = ("password", "kata sandi", "sandi", "kode akses")


def detect_password_field(body_lower):
    """True kalau soal tampak memerlukan password. Hanya ya/tidak — TIDAK pernah
    membaca atau mengembalikan nilai password apa pun."""
    b = body_lower
    for w in GOOGLE_PW_WARNINGS:          # buang peringatan Google supaya tidak salah deteksi
        b = b.replace(w, " ")
    return any(h in b for h in PW_FIELD_HINTS)


def extract_title(raw):
    """Judul soal (metadata publik, bukan rahasia)."""
    m = re.search(r"<title[^>]*>(.*?)</title>", raw, re.I | re.S)
    if not m:
        return ""
    t = re.sub(r"\s+", " ", m.group(1)).strip()
    for suf in (" - Google Forms", " - Google Formulir"):
        if t.endswith(suf):
            t = t[: -len(suf)].strip()
    return t


def check_form(url):
    """Status + metadata PUBLIK saja: status akses, apakah password diperlukan (ya/tidak),
    dan judul. TIDAK pernah membaca nilai password/kredensial apa pun."""
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36",
        "Accept-Language": "id,en;q=0.8",
    })
    try:
        resp = urllib.request.urlopen(req, timeout=20)
        final = resp.geturl().lower()
        raw = resp.read(400_000).decode("utf-8", "replace")
        body = raw.lower()
    except urllib.error.HTTPError as e:
        # 401/403 dari server biasanya blokir sementara ke IP GitHub, BUKAN tanda privat.
        # Form yang benar-benar privat mengarahkan ke halaman login (ditangkap di bawah).
        return {"status": "error", "perlu_password": None, "judul": "", "why": "http %s (dianggap gagal, pakai status lama)" % e.code}
    except Exception as e:
        return {"status": "error", "perlu_password": None, "judul": "", "why": "gagal: %s" % type(e).__name__}

    # Form Google yang benar-benar termuat selalu menyertakan blob datanya.
    has_form_data = ("fb_public_load_data_" in body) or ("fb_load_data_" in body)
    login_redirect = any(h in final for h in LOGIN_HINTS)
    closed_redirect = "closedform" in final           # Google mengalihkan form tertutup ke .../closedform
    closed_message = any(h in body for h in CLOSED_MSG_HINTS)

    if login_redirect and not has_form_data:
        status, why = "privat", "redirect ke login: %s" % final
    elif closed_redirect:
        status, why = "ditutup", "dialihkan ke /closedform"
    elif has_form_data:
        status, why = "terbuka", ""   # form termuat (walau ada gerbang password) = bisa diakses
    elif closed_message:
        status, why = "ditutup", "ada pesan 'tidak menerima jawaban / belum dibuka'"
    elif any(h in body for h in NEED_ACCESS_HINTS):
        status, why = "privat", "halaman 'perlu akses/izin' (tanpa data form)"
    else:
        status, why = "terbuka", "tidak ada tanda terkunci"

    # metadata hanya relevan saat soal benar-benar terbuka
    perlu = detect_password_field(body) if status == "terbuka" else None
    judul = extract_title(raw) if status == "terbuka" else ""
    return {"status": status, "perlu_password": perlu, "judul": judul, "why": why}


def add_statuses(sections, old_sections):
    """Isi status + metadata publik tiap link. Kalau cek gagal ('error'),
    pakai nilai lama supaya tidak memicu notifikasi palsu."""
    old = {}
    for s in old_sections or []:
        for l in s.get("links", []):
            old[l["url"]] = l
    for s in sections:
        for l in s["links"]:
            info = check_form(l["url"])
            prev = old.get(l["url"], {})
            if info["status"] == "error":
                l["status"] = prev.get("status", "terbuka")
                l["perlu_password"] = prev.get("perlu_password")
                l["judul"] = prev.get("judul", "")
            else:
                l["status"] = info["status"]
                l["perlu_password"] = info["perlu_password"]
                l["judul"] = info["judul"]
            pw = {True: "perlu-password", False: "tanpa-password", None: "-"}[l["perlu_password"]]
            why = info.get("why", "")
            print(f"   [{l['status']}] [{pw}] {l['name']}" + (f"  <- {why}" if why else ""))


def sync_one(source_url, output):
    req = urllib.request.Request(source_url, headers={
        "User-Agent": "Mozilla/5.0 (sync kelas)",
        "Referer": "https://sites.google.com/",
    })
    html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
    sections = parse(html)
    total = sum(len(s["links"]) for s in sections)
    if total == 0:
        # Info untuk mencari tahu kenapa tidak ada soal yang terbaca.
        print(f"{output}: tidak ada soal ditemukan; file lama dibiarkan.")
        print(f"  ukuran halaman: {len(html)} karakter, jumlah tag <a: {html.lower().count('<a ')}, "
              f"ada 'Akses Ditolak': {'Akses Ditolak' in html}, ada 'docs.google.com': {'docs.google.com' in html}")
        print("  awal halaman:", " ".join(html[:400].split()))
        return
    try:
        with open(output, encoding="utf-8") as f:
            old = json.load(f)
    except (FileNotFoundError, ValueError):
        old = {}
    add_statuses(sections, old.get("sections"))
    if old.get("sections") == sections:
        print(f"{output}: tidak ada perubahan.")
        return
    data = {"updated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "sections": sections}
    with open(output, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"{output}: disimpan, {total} soal dalam {len(sections)} bagian.")


def main():
    failed = False
    for output, url in SOURCES.items():
        try:
            sync_one(url, output)
        except Exception as e:  # satu halaman gagal tidak menghentikan yang lain
            print(f"{output}: GAGAL - {e}")
            failed = True
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
