import asyncio
import os
import unittest

os.environ["DB"] = ":memory:"
os.environ["DEVICE_KEY"] = "unit-test-device-key"

from fastapi import HTTPException

import main


class YoloOccupancyTests(unittest.TestCase):
    def setUp(self):
        main.klien.clear()
        main.run("UPDATE status_okupansi SET status='KOSONG' WHERE id_meja=1")

    def test_accepts_yolo_table_name_and_normalizes_status(self):
        result = asyncio.run(
            main.ok_update(
                main.Ok(
                    meja="  meja 1 ",
                    status="terisi",
                    lantai=1,
                    kursi=4,
                    kamera="CAM1",
                    berubah_pada="2026-12-16T12:00:00+00:00",
                    dikirim_pada="2026-12-16T12:00:01+00:00",
                ),
                None,
            )
        )

        self.assertEqual(result, {"ok": True, "berubah": True})
        self.assertEqual(
            main.q("SELECT status FROM status_okupansi WHERE id_meja=1")[0]["status"],
            "TERISI",
        )

    def test_keeps_numeric_id_payload_supported(self):
        result = asyncio.run(
            main.ok_update(main.Ok(id_meja=1, status="TERISI"), None)
        )

        self.assertEqual(result, {"ok": True, "berubah": True})

    def test_rejects_unmapped_yolo_table_name(self):
        with self.assertRaises(HTTPException) as error:
            asyncio.run(
                main.ok_update(main.Ok(meja="ROI-A", status="TERISI"), None)
            )

        self.assertEqual(error.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
