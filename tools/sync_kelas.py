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
        if old.get("sections") == sections:
            print(f"{output}: tidak ada perubahan.")
            return
    except (FileNotFoundError, ValueError):
        pass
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
