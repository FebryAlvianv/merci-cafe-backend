# Backend Merci Cafe
1. `pip install -r requirements.txt`
2. `DEVICE_KEY=rahasia-anda uvicorn main:app --host 0.0.0.0 --port 8000`
3. Database SQLite `merci.db` dibuat otomatis (11 tabel bab 6) beserta data awal.
4. Akun awal: admin / admin123 (boleh CRUD), karyawan / karyawan123 (hanya baca). Ganti segera lewat tab Admin.
5. Uji tanpa perangkat keras: `python simulasi.py http://localhost:8000 rahasia-anda`
6. Docs interaktif: http://localhost:8000/docs
Reader ESP32 dan server inferensi memakai header `X-API-Key`; aplikasi memakai `Authorization: Bearer <token>`.
Firmware ESP32 yang mengirim satu bacaan dengan format `{ "nomor", "id_reader", "lantai", "rssi" }` dapat memakai `POST /api/ble-scan`. Reader dan tag baru didaftarkan saat menerima bacaan pertama yang valid; URL server dan `X-API-Key` harus cocok dengan konfigurasi Railway.
