# Backend Merci Cafe
1. `pip install -r requirements.txt`
2. `DEVICE_KEY=rahasia-anda uvicorn main:app --host 0.0.0.0 --port 8000`
3. Database SQLite `merci.db` dibuat otomatis (11 tabel bab 6) beserta data awal.
4. Akun awal: admin / admin123 (boleh CRUD), karyawan / karyawan123 (hanya baca). Ganti segera lewat tab Admin.
5. Uji tanpa perangkat keras: `python simulasi.py http://localhost:8000 rahasia-anda`
6. Docs interaktif: http://localhost:8000/docs
Reader ESP32 dan server inferensi memakai header `X-API-Key`; aplikasi memakai `Authorization: Bearer <token>`.
Firmware ESP32 yang mengirim satu bacaan dengan format `{ "nomor", "id_reader", "lantai", "rssi" }` dapat memakai `POST /api/ble-scan`. Reader dan tag baru didaftarkan saat menerima bacaan pertama yang valid; URL server dan `X-API-Key` harus cocok dengan konfigurasi Railway.
Preview RTSP di APK memakai `GET /api/admin/kamera/{id_kamera}/rtsp` (admin saja, respons tidak di-cache). Pemutaran langsung hanya berfungsi saat perangkat berada di jaringan yang dapat menjangkau NVR.

## Update okupansi dari YOLO
Laptop YOLO mengirim JSON status saja ke `POST /api/okupansi/update`; frame dan video tidak dikirim. Endpoint menerima ID angka `id_meja` dari backend atau nama meja dari file ROI:

```json
{"meja": "Meja 1", "status": "TERISI"}
```

Pencocokan nama meja tidak membedakan huruf besar/kecil dan mengabaikan spasi di awal/akhir. Nama ROI harus cocok dengan `nama_meja` pada daftar meja backend. Format lama `{"id_meja": 1, "status": "TERISI"}` tetap didukung. Kirim header `X-API-Key` dengan nilai rahasia yang sama seperti `DEVICE_KEY` di backend; script YOLO membacanya dari variabel lingkungan `API_KEY`. Arahkan argumen `--api` ke URL backend `/api/okupansi/update`. Perubahan status akan dikirim ke aplikasi yang sedang login.
