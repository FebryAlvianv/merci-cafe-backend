"""Simulasi reader ESP32 + server inferensi untuk uji tanpa perangkat keras.
Pakai: python simulasi.py http://localhost:8000 ganti-key-perangkat"""
import json, random, sys, time, urllib.request
base, key = (sys.argv + ["http://localhost:8000", "ganti-key-perangkat"])[1:3]
def kirim(path, data):
    r = urllib.request.Request(base + path, json.dumps(data).encode(), {"Content-Type": "application/json", "X-API-Key": key})
    urllib.request.urlopen(r, timeout=5).read()
readers = ["R-L1-JENDELA", "R-L1-KASIR", "R-L2-KIRI", "R-L2-KANAN"]
tags = ["A20", "A21", "A22", "A25", "A28", "A30", "A31", "A32", "A33"]
rumah = {t: random.choice(readers) for t in tags}
n = 0
while True:
    n += 1
    for r in readers:  # tiap reader mendengar tag: kuat bila tag di zonanya
        kirim("/api/reader/readings", {"reader_id": r, "timestamp": int(time.time()), "readings": [{"tag_id": t, "rssi": random.randint(-62, -55) if rumah[t] == r else random.randint(-84, -72)} for t in tags]})
    if n % 5 == 0: rumah[random.choice(tags)] = random.choice(readers)
    if n % 3 == 0: kirim("/api/okupansi/update", {"id_meja": random.randint(1, 8), "status": random.choice(["TERISI", "KOSONG"])})
    time.sleep(3)
