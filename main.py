"""Backend Merci Cafe: FastAPI + SQLite sesuai bab 6-7 dokumen perancangan.
Peran: admin (CRUD) dan karyawan (hanya baca). Jalankan: uvicorn main:app --host 0.0.0.0 --port 8000"""
import asyncio, hashlib, json, os, secrets, sqlite3, time
from collections import defaultdict, deque
from fastapi import Depends, FastAPI, Header, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

DEVICE_KEY = os.environ.get("DEVICE_KEY", "ganti-key-perangkat")
RSSI_MIN, HYST, JENDELA, SAMPEL = -85, 4, 6, 5  # dBm, dBm, detik, jumlah sampel (bab 4.1)

db = sqlite3.connect(os.environ.get("DB", "merci.db"), check_same_thread=False)
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS pengguna(id_pengguna INTEGER PRIMARY KEY AUTOINCREMENT, nama TEXT UNIQUE, peran TEXT CHECK(peran IN ('admin','karyawan')), kata_sandi_hash TEXT);
CREATE TABLE IF NOT EXISTS nomor_meja(id_nomor INTEGER PRIMARY KEY AUTOINCREMENT, nomor TEXT UNIQUE, aktif INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS tag_ble(id_tag INTEGER PRIMARY KEY AUTOINCREMENT, uuid TEXT, id_nomor INTEGER UNIQUE, aktif INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS reader(id_reader TEXT PRIMARY KEY, nama TEXT, lantai INTEGER, zona TEXT, aktif INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS lokasi_terkini(id_nomor INTEGER PRIMARY KEY, id_reader TEXT, lantai INTEGER, zona TEXT, rssi INTEGER, diperbarui_pada INTEGER);
CREATE TABLE IF NOT EXISTS riwayat_lokasi(id_riwayat INTEGER PRIMARY KEY AUTOINCREMENT, id_nomor INTEGER, id_reader TEXT, lantai INTEGER, zona TEXT, rssi INTEGER, waktu INTEGER);
CREATE TABLE IF NOT EXISTS meja_fisik(id_meja INTEGER PRIMARY KEY AUTOINCREMENT, nama_meja TEXT, lantai INTEGER, kapasitas INTEGER);
CREATE TABLE IF NOT EXISTS kamera(id_kamera INTEGER PRIMARY KEY AUTOINCREMENT, nama TEXT, lantai INTEGER, alamat_rtsp TEXT);
CREATE TABLE IF NOT EXISTS roi_meja(id_roi INTEGER PRIMARY KEY AUTOINCREMENT, id_meja INTEGER UNIQUE, id_kamera INTEGER, koordinat_poligon TEXT);
CREATE TABLE IF NOT EXISTS status_okupansi(id_meja INTEGER PRIMARY KEY, status TEXT, diperbarui_pada INTEGER);
CREATE TABLE IF NOT EXISTS riwayat_okupansi(id_riwayat INTEGER PRIMARY KEY AUTOINCREMENT, id_meja INTEGER, status TEXT, waktu INTEGER);
""")

def hsh(p, salt=None):
    salt = salt or secrets.token_hex(8)
    return salt + "$" + hashlib.pbkdf2_hmac("sha256", p.encode(), salt.encode(), 100_000).hex()
def q(sql, a=()): return [dict(r) for r in db.execute(sql, a).fetchall()]
def run(sql, a=()):
    c = db.execute(sql, a); db.commit(); return c

if not q("SELECT 1 FROM pengguna"):  # data awal
    run("INSERT INTO pengguna(nama,peran,kata_sandi_hash) VALUES('admin','admin',?)", (hsh("admin123"),))
    run("INSERT INTO pengguna(nama,peran,kata_sandi_hash) VALUES('karyawan','karyawan',?)", (hsh("karyawan123"),))
    for i, l, z in [("R-L1-JENDELA", 1, "Dekat Jendela"), ("R-L1-KASIR", 1, "Dekat Kasir"), ("R-L2-KIRI", 2, "Sudut Kiri"), ("R-L2-KANAN", 2, "Sudut Kanan")]:
        run("INSERT INTO reader VALUES(?,?,?,?,1)", (i, i, l, z))
    for n in ["A20", "A21", "A22", "A25", "A28", "A30", "A31", "A32", "A33"]:
        c = run("INSERT INTO nomor_meja(nomor) VALUES(?)", (n,))
        run("INSERT INTO tag_ble(uuid,id_nomor) VALUES(?,?)", ("merci-" + n, c.lastrowid))
    for i in range(1, 9):
        run("INSERT INTO meja_fisik(nama_meja,lantai,kapasitas) VALUES(?,?,?)", (f"Meja {i}", 1 if i <= 4 else 2, 2 if i % 2 else 4))
        run("INSERT INTO status_okupansi VALUES(?,?,?)", (i, "KOSONG", int(time.time())))
    for n, l in [("CCTV Lantai 1", 1), ("CCTV Lantai 2", 2)]:
        run("INSERT INTO kamera(nama,lantai,alamat_rtsp) VALUES(?,?,'')", (n, l))

app = FastAPI(title="Merci Cafe API")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
sesi, klien = {}, set()

def siar():
    for k in list(klien): k.put_nowait(1)

def user(authorization: str | None = Header(default=None)):
    if not authorization:
        raise HTTPException(401, "Belum login")
    skema, _, token = authorization.partition(" ")
    if skema.lower() != "bearer" or not token:
        raise HTTPException(401, "Format Authorization tidak valid")
    if token not in sesi:
        raise HTTPException(401, "Belum login")
    return sesi[token]
def admin(u=Depends(user)):
    if u["peran"] != "admin": raise HTTPException(403, "Hanya admin yang boleh mengubah data")
    return u
def perangkat(x_api_key: str | None = Header(default=None)):
    if x_api_key != DEVICE_KEY:
        raise HTTPException(401, "API key perangkat salah")

class Login(BaseModel):
    username: str
    password: str
@app.post("/api/login")
async def login(b: Login):
    r = q("SELECT * FROM pengguna WHERE nama=?", (b.username,))
    if not r or not secrets.compare_digest(hsh(b.password, r[0]["kata_sandi_hash"].split("$")[0]), r[0]["kata_sandi_hash"]):
        raise HTTPException(401, "Pengguna atau kata sandi salah")
    t = secrets.token_hex(16); sesi[t] = r[0]
    return {"token": t, "peran": r[0]["peran"]}

# ---- Subsistem A: BLE ----
class Bacaan(BaseModel):
    tag_id: str
    rssi: int
class Pesan(BaseModel):
    reader_id: str
    timestamp: int = 0
    readings: list[Bacaan]
class ScanBle(BaseModel):
    nomor: str
    id_reader: str
    lantai: int
    rssi: int
halus, terakhir = defaultdict(lambda: deque(maxlen=SAMPEL)), {}
def rata(k): return sum(halus[k]) / len(halus[k])

def _lantai_reader(reader_id: str, lantai_payload: int) -> int:
    reader = reader_id.upper().replace("_", "-")
    if reader.startswith(("R-", "RLT", "RT")):
        return 1
    if reader.startswith(("L-", "LLT")):
        return 2
    return lantai_payload

def _proses_bacaan(reader_id: str, tag_id: str, rssi: int, now: int) -> bool:
    n = q("SELECT id_nomor FROM nomor_meja WHERE nomor=? AND aktif=1", (tag_id,))
    if not n or rssi < RSSI_MIN:
        return False
    idn, k = n[0]["id_nomor"], (n[0]["id_nomor"], reader_id)
    halus[k].append(rssi)
    terakhir[k] = now
    candidates = [(r, rata((i, r))) for (i, r), t in terakhir.items() if i == idn and now - t <= JENDELA]
    if not candidates:
        rid, rs = reader_id, float(rssi)
    else:
        rid, rs = max(candidates, key=lambda x: x[1])
    cur = q("SELECT * FROM lokasi_terkini WHERE id_nomor=?", (idn,))
    if cur and rid != cur[0]["id_reader"]:
        ck = (idn, cur[0]["id_reader"])
        cs = rata(ck) if halus[ck] and now - terakhir.get(ck, 0) <= JENDELA else -999
        if rs < cs + HYST:
            rid, rs = cur[0]["id_reader"], cs
    rd = q("SELECT lantai,zona FROM reader WHERE id_reader=? AND aktif=1", (rid,))
    if not rd:
        return False
    if cur and cur[0]["id_reader"] == rid:
        run("UPDATE lokasi_terkini SET rssi=?, diperbarui_pada=? WHERE id_nomor=?", (round(rs), now, idn))
    else:
        run("INSERT OR REPLACE INTO lokasi_terkini VALUES(?,?,?,?,?,?)", (idn, rid, rd[0]["lantai"], rd[0]["zona"], round(rs), now))
        run("INSERT INTO riwayat_lokasi(id_nomor,id_reader,lantai,zona,rssi,waktu) VALUES(?,?,?,?,?,?)", (idn, rid, rd[0]["lantai"], rd[0]["zona"], round(rs), now))
    return True

def _bersihkan_jejak_nomor(id_nomor: int):
    for key in list(halus):
        if key[0] == id_nomor:
            del halus[key]
    for key in list(terakhir):
        if key[0] == id_nomor:
            del terakhir[key]
    run("DELETE FROM lokasi_terkini WHERE id_nomor=?", (id_nomor,))
    run("DELETE FROM riwayat_lokasi WHERE id_nomor=?", (id_nomor,))

@app.post("/api/reader/readings")
async def readings(p: Pesan, _=Depends(perangkat)):
    if not q("SELECT 1 FROM reader WHERE id_reader=? AND aktif=1", (p.reader_id,)): raise HTTPException(404, "Reader tidak dikenal")
    now, ubah = int(time.time()), False
    for b in p.readings:
        ubah = _proses_bacaan(p.reader_id, b.tag_id, b.rssi, now) or ubah
    if ubah: siar()
    return {"ok": True}

@app.post("/api/ble-scan")
async def ble_scan(b: ScanBle, _=Depends(perangkat)):
    tag_id, reader_id = b.nomor.strip(), b.id_reader.strip()
    if not tag_id or not reader_id:
        raise HTTPException(422, "nomor dan id_reader wajib diisi")
    lantai = _lantai_reader(reader_id, b.lantai)
    if lantai not in (1, 2):
        raise HTTPException(422, "lantai harus 1 atau 2")
    if b.rssi < -127 or b.rssi > 0:
        raise HTTPException(422, "rssi harus bernilai -127 sampai 0 dBm")
    if b.rssi < RSSI_MIN:
        return {"ok": True, "diabaikan": "RSSI di bawah ambang"}

    rd = q("SELECT lantai,aktif FROM reader WHERE id_reader=?", (reader_id,))
    if rd and not rd[0]["aktif"]:
        raise HTTPException(409, "Reader tidak aktif")
    if rd and rd[0]["lantai"] != lantai:
        raise HTTPException(422, "lantai tidak sesuai dengan konfigurasi reader")
    if not rd:
        run("INSERT INTO reader(id_reader,nama,lantai,zona) VALUES(?,?,?,?)", (reader_id, reader_id, lantai, f"Lantai {lantai}"))

    tag = q("SELECT id_nomor,aktif FROM nomor_meja WHERE nomor=?", (tag_id,))
    if tag and not tag[0]["aktif"]:
        raise HTTPException(409, "Tag tidak aktif")
    if not tag:
        c = run("INSERT INTO nomor_meja(nomor) VALUES(?)", (tag_id,))
        run("INSERT INTO tag_ble(uuid,id_nomor) VALUES(?,?)", ("ble-" + tag_id, c.lastrowid))

    if _proses_bacaan(reader_id, tag_id, b.rssi, int(time.time())):
        siar()
    return {"ok": True}

# ---- Subsistem B: okupansi ----
class Ok(BaseModel):
    id_meja: int | None = None
    meja: str | None = None
    status: str
@app.post("/api/okupansi/update")
async def ok_update(b: Ok, _=Depends(perangkat)):
    s = b.status.strip().upper()
    if s not in ("TERISI", "KOSONG"): raise HTTPException(422, "status harus TERISI atau KOSONG")

    if b.id_meja is None:
        nama = (b.meja or "").strip()
        if not nama:
            raise HTTPException(422, "id_meja atau nama meja wajib diisi")
        rows = q("SELECT id_meja FROM meja_fisik WHERE nama_meja=? COLLATE NOCASE", (nama,))
        if not rows:
            raise HTTPException(404, f"Meja '{nama}' tidak terdaftar")
        id_meja = rows[0]["id_meja"]
    else:
        id_meja = b.id_meja
        rows = q("SELECT nama_meja FROM meja_fisik WHERE id_meja=?", (id_meja,))
        if not rows:
            raise HTTPException(404, "Meja tidak ada")
        if b.meja and b.meja.strip().casefold() != rows[0]["nama_meja"].strip().casefold():
            raise HTTPException(422, "id_meja dan nama meja tidak cocok")

    cur = q("SELECT status FROM status_okupansi WHERE id_meja=?", (id_meja,))
    if cur and cur[0]["status"] == s: return {"ok": True, "berubah": False}
    now = int(time.time())
    run("INSERT OR REPLACE INTO status_okupansi VALUES(?,?,?)", (id_meja, s, now))
    run("INSERT INTO riwayat_okupansi(id_meja,status,waktu) VALUES(?,?,?)", (id_meja, s, now))
    siar()
    return {"ok": True, "berubah": True}

@app.get("/api/inferensi/config")  # untuk server inferensi: alamat RTSP + ROI
async def inferensi(_=Depends(perangkat)):
    return {"kamera": q("SELECT * FROM kamera"), "roi": q("SELECT * FROM roi_meja")}

# ---- Baca (admin dan karyawan) ----
@app.get("/api/lokasi")
async def lokasi(_=Depends(user)):
    rows = q("SELECT n.nomor,l.id_reader,l.zona,l.lantai,l.rssi,l.diperbarui_pada FROM lokasi_terkini l JOIN nomor_meja n USING(id_nomor) WHERE n.aktif=1")
    for row in rows:
        row["lantai"] = _lantai_reader(row["id_reader"], row["lantai"])
    return rows
@app.get("/api/lokasi/{nomor}/riwayat")
async def riwayat(nomor: str, _=Depends(user)):
    rows = q("SELECT r.id_reader,r.lantai,r.zona,r.rssi,r.waktu FROM riwayat_lokasi r JOIN nomor_meja n USING(id_nomor) WHERE n.nomor=? ORDER BY r.id_riwayat DESC LIMIT 100", (nomor,))
    for row in rows:
        row["lantai"] = _lantai_reader(row["id_reader"], row["lantai"])
        row.pop("id_reader", None)
    return rows
@app.get("/api/okupansi")
async def okupansi(_=Depends(user)):
    return q("SELECT m.id_meja,m.nama_meja,m.lantai,m.kapasitas,s.status,s.diperbarui_pada FROM meja_fisik m JOIN status_okupansi s USING(id_meja)")
@app.get("/api/stream")
async def stream(_=Depends(user)):
    qq = asyncio.Queue(); klien.add(qq)
    async def gen():
        try:
            yield "data: hai\n\n"
            while True:
                try:
                    await asyncio.wait_for(qq.get(), 20); yield "data: ubah\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            klien.discard(qq)
    return StreamingResponse(gen(), media_type="text/event-stream")

# ---- CRUD: hanya admin ----
class Roi(BaseModel):
    id_kamera: int | None = None
    titik: list[list[float]]
@app.get("/api/admin/roi")
async def roi_list(_=Depends(admin)):
    return [{"id_meja": r["id_meja"], "id_kamera": r["id_kamera"], "titik": json.loads(r["koordinat_poligon"])} for r in q("SELECT * FROM roi_meja")]
@app.put("/api/admin/roi/{id_meja}")
async def roi_put(id_meja: int, b: Roi, _=Depends(admin)):
    if len(b.titik) < 3: raise HTTPException(422, "ROI minimal 3 titik")
    run("INSERT INTO roi_meja(id_meja,id_kamera,koordinat_poligon) VALUES(?,?,?) ON CONFLICT(id_meja) DO UPDATE SET id_kamera=excluded.id_kamera, koordinat_poligon=excluded.koordinat_poligon", (id_meja, b.id_kamera, json.dumps(b.titik)))
    return {"ok": True}
@app.delete("/api/admin/roi/{id_meja}")
async def roi_del(id_meja: int, _=Depends(admin)):
    run("DELETE FROM roi_meja WHERE id_meja=?", (id_meja,)); return {"ok": True}

@app.get("/api/admin/kamera/{id_kamera}/rtsp")
async def kamera_rtsp(id_kamera: int, response: Response, _=Depends(admin)):
    rows = q("SELECT alamat_rtsp FROM kamera WHERE id_kamera=?", (id_kamera,))
    if not rows: raise HTTPException(404, "Kamera tidak ada")
    response.headers["Cache-Control"] = "no-store"
    return {"alamat_rtsp": rows[0]["alamat_rtsp"]}

TBL = {"reader": ("reader", "id_reader", ["id_reader", "nama", "lantai", "zona", "aktif"]),
       "kamera": ("kamera", "id_kamera", ["nama", "lantai", "alamat_rtsp"]),
       "pengguna": ("pengguna", "id_pengguna", ["nama", "peran"]),
       "meja": ("meja_fisik", "id_meja", ["nama_meja", "lantai", "kapasitas"]),
       "nomor": ("nomor_meja", "id_nomor", ["nomor", "aktif"])}
def tbl(res):
    if res not in TBL: raise HTTPException(404, "Sumber tidak dikenal")
    return TBL[res]

@app.get("/api/admin/{res}")
async def a_list(res: str, _=Depends(admin)):
    t, pk, cols = tbl(res)
    rows = q(f"SELECT {pk},{','.join(c for c in cols if c != pk)} FROM {t}")
    for r in rows:
        if res == "kamera": r["alamat_rtsp"] = "••••"  # alamat RTSP tidak dikirim ke aplikasi
    return rows
@app.post("/api/admin/{res}")
async def a_add(res: str, b: dict, _=Depends(admin)):
    t, pk, cols = tbl(res)
    d = {c: b[c] for c in cols if c in b}
    if res == "pengguna":
        if b.get("peran") not in ("admin", "karyawan") or not b.get("kata_sandi"): raise HTTPException(422, "Peran (admin/karyawan) dan kata sandi wajib")
        d["kata_sandi_hash"] = hsh(b["kata_sandi"])
    if res == "reader": d.setdefault("nama", d.get("id_reader"))
    if not d: raise HTTPException(422, "Data kosong")
    try:
        c = run(f"INSERT INTO {t}({','.join(d)}) VALUES({','.join('?' * len(d))})", tuple(d.values()))
    except sqlite3.IntegrityError as e:
        raise HTTPException(409, str(e))
    if res == "meja": run("INSERT INTO status_okupansi VALUES(?,?,?)", (c.lastrowid, "KOSONG", int(time.time())))
    siar(); return {"id": c.lastrowid}
@app.put("/api/admin/{res}/{rid}")
async def a_put(res: str, rid: str, b: dict, _=Depends(admin)):
    t, pk, cols = tbl(res)
    d = {c: b[c] for c in cols if c in b and c != pk}
    if res == "pengguna" and b.get("kata_sandi"): d["kata_sandi_hash"] = hsh(b["kata_sandi"])
    if res == "pengguna" and d.get("peran", "admin") not in ("admin", "karyawan"): raise HTTPException(422, "Peran tidak valid")
    if not d: raise HTTPException(422, "Tidak ada perubahan")
    run(f"UPDATE {t} SET {','.join(k + '=?' for k in d)} WHERE {pk}=?", (*d.values(), rid))
    siar(); return {"ok": True}
@app.delete("/api/admin/{res}/{rid}")
async def a_del(res: str, rid: str, u=Depends(admin)):
    t, pk, cols = tbl(res)
    if res == "pengguna" and str(u["id_pengguna"]) == rid: raise HTTPException(409, "Tidak bisa menghapus akun sendiri")
    if res == "meja":
        for x in ("status_okupansi", "roi_meja", "riwayat_okupansi"): run(f"DELETE FROM {x} WHERE id_meja=?", (rid,))
    if res == "nomor":
        _bersihkan_jejak_nomor(int(rid))
    if res == "reader":
        run("DELETE FROM lokasi_terkini WHERE id_reader=?", (rid,))
        run("DELETE FROM riwayat_lokasi WHERE id_reader=?", (rid,))
        for key in list(halus):
            if key[1] == rid:
                del halus[key]
        for key in list(terakhir):
            if key[1] == rid:
                del terakhir[key]
    run(f"DELETE FROM {t} WHERE {pk}=?", (rid,))
    siar(); return {"ok": True}
