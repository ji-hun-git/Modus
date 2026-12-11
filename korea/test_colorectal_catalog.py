"""Verify the cancer vocabulary in an ODcloud-shaped response and the portable seed."""
import json
import unittest
from unittest.mock import patch

from . import public_tests as public


class ColorectalCatalogTest(unittest.TestCase):
    def test_same_cancer_rows_in_paged_api_and_offline_archive(self):
        seed = public.TestCatalog(offline=True).get()["nhis"]
        rows = []
        for category, selected in (("일반", seed["rows"]), ("암", seed["colorectalRows"])):
            for row in selected:
                code = row["code"]
                rows.append(dict(zip(public.COLUMNS, (code, row["name"], code[0], category))))
        metadata = {"identifier": "15133104", "encodingFormat": "CSV",
                    "creator": {"name": "국민건강보험공단"}, "alternateName": seed["edition"],
                    "dateModified": seed["metadataUpdated"]}
        packets = [metadata, {"page": 1, "totalCount": len(rows), "data": rows[:-2]},
                   {"page": 2, "totalCount": len(rows), "data": rows[-2:]}]
        with patch.object(public, "get_bytes", side_effect=[json.dumps(p).encode() for p in packets]):
            result = public.read_screening("synthetic-api-test")
        self.assertEqual(result["channel"], "공단 공공데이터 API")
        self.assertEqual(result["colorectalRows"], seed["colorectalRows"])
        self.assertEqual({r["code"] for r in result["colorectalRows"]}, public.COLON_CODES)
        for damaged in (rows[:-1], rows + rows[-1:], rows[:-1] + [{**rows[-1], "도메인구분": "일반"}]):
            with self.assertRaises(ValueError):
                public.colorectal_rows(damaged)
