from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from compare_price import BASE_DIR, compare_datasets


class ComparePriceTests(unittest.TestCase):
    def test_assignment_dataset(self) -> None:
        res = compare_datasets(BASE_DIR / "catalog.csv", BASE_DIR / "price.csv")

        self.assertEqual([x["sku"] for x in res["new"]], ["PBM-810"])
        self.assertEqual(res["new"][0]["unit_price"], Decimal("1790.00"))
        self.assertEqual(res["new"][0]["unit_stock"], 4)
        self.assertEqual(res["new"][0]["publish_status"], "доступен для публикации")
        self.assertEqual(res["new"][0]["price_lines"], [9])

        changed_by_sku = {x["sku"]: x for x in res["changed"]}
        self.assertEqual(set(changed_by_sku.keys()), {"PBM-101", "PBM-205", "PBM-410"})

        self.assertEqual(changed_by_sku["PBM-101"]["old_price"], Decimal("240.00"))
        self.assertEqual(changed_by_sku["PBM-101"]["new_price"], Decimal("260.00"))
        self.assertEqual(changed_by_sku["PBM-101"]["old_stock"], 6)
        self.assertEqual(changed_by_sku["PBM-101"]["new_stock"], 9)
        self.assertEqual(changed_by_sku["PBM-101"]["price_lines"], [2, 11])
        self.assertEqual(changed_by_sku["PBM-101"]["publish_status"], "доступен для публикации")

        self.assertEqual(changed_by_sku["PBM-205"]["old_price"], Decimal("220.00"))
        self.assertEqual(changed_by_sku["PBM-205"]["new_price"], Decimal("240.00"))
        self.assertEqual(changed_by_sku["PBM-205"]["old_stock"], 2)
        self.assertEqual(changed_by_sku["PBM-205"]["new_stock"], 20)
        self.assertEqual(changed_by_sku["PBM-205"]["price_lines"], [3])

        self.assertEqual(changed_by_sku["PBM-410"]["old_price"], Decimal("900.00"))
        self.assertEqual(changed_by_sku["PBM-410"]["new_price"], Decimal("900.00"))
        self.assertEqual(changed_by_sku["PBM-410"]["old_stock"], 3)
        self.assertEqual(changed_by_sku["PBM-410"]["new_stock"], 0)
        self.assertEqual(changed_by_sku["PBM-410"]["change_type"], "наличие")
        self.assertEqual(changed_by_sku["PBM-410"]["publish_status"], "недоступен для публикации")

        self.assertEqual([x["sku"] for x in res["unchanged"]], ["PBM-700"])
        self.assertEqual(res["unchanged"][0]["unit_price"], Decimal("600.00"))
        self.assertEqual(res["unchanged"][0]["unit_stock"], 8)

        self.assertEqual([x["sku"] for x in res["identical_dups"]], ["PBM-101"])
        self.assertEqual(res["identical_dups"][0]["lines"], [2, 11])

        review_by_sku = {x["sku"]: x for x in res["review"]}
        self.assertEqual(set(review_by_sku.keys()), {"PBM-310", "PBM-520", "PBM-820"})
        self.assertEqual(review_by_sku["PBM-310"]["lines"], [4, 5])
        self.assertEqual(review_by_sku["PBM-520"]["lines"], [7])
        self.assertEqual(review_by_sku["PBM-820"]["lines"], [10])
        self.assertEqual(res["missing"], [])

    def test_custom_edge_cases_and_new_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cat_path = tmp_dir / "cat.csv"
            price_path = tmp_dir / "pr.csv"

            # Без заголовка, cp1251, пробелы в цене и запятая
            cat_path.write_text(
                "SKU-1;1 250,50;4\n"
                "SKU-MISSING;500;2\n",
                encoding="cp1251",
            )
            price_path.write_text(
                " sku-1 ;Болт М8;2501,00;2;2\n"      # та же цена/шт (1250.50) и остаток (4 шт)
                "SKU-1;Болт М8;1250,50;1;4\n"        # идентичный дубль по результату за штуку
                "SKU-NEW0;Гайка;150;1;0\n"           # новый товар с нулевым остатком
                "SKU-MIX;Шайба;200;1;3\n"            # валидная строка...
                "sku-mix;Шайба;;1;3\n",              # ...плюс битая строка того же артикула -> на проверку
                encoding="cp1251",
            )

            res = compare_datasets(cat_path, price_path)

            self.assertEqual([x["sku"] for x in res["unchanged"]], ["SKU-1"])
            self.assertEqual(res["unchanged"][0]["price_lines"], [1, 2])
            self.assertEqual([x["sku"] for x in res["identical_dups"]], ["SKU-1"])

            self.assertEqual([x["sku"] for x in res["new"]], ["SKU-NEW0"])
            self.assertEqual(res["new"][0]["unit_stock"], 0)
            self.assertEqual(res["new"][0]["publish_status"], "недоступен для публикации")

            self.assertEqual([x["sku"] for x in res["missing"]], ["SKU-MISSING"])

            self.assertEqual([x["sku"] for x in res["review"]], ["SKU-MIX"])
            self.assertEqual(res["review"][0]["lines"], [4, 5])


if __name__ == "__main__":
    unittest.main()
