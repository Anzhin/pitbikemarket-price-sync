import argparse
import csv
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
import re
import sys

BASE_DIR = Path(__file__).resolve().parent
HEADER_MARKERS = ("артикул", "sku", "цена", "остаток", "название", "price", "stock")


@dataclass
class CatalogRow:
    line_no: int
    raw_sku: str
    sku: str
    unit_price: Decimal | None = None
    unit_stock: int | None = None
    errors: list[str] = field(default_factory=list)


@dataclass
class PriceRow:
    line_no: int
    raw_sku: str
    sku: str
    name: str
    raw_pack_price: str
    raw_pack_size: str
    raw_pack_stock: str
    unit_price: Decimal | None = None
    unit_stock: int | None = None
    errors: list[str] = field(default_factory=list)


def normalize_sku(raw: str) -> str:
    cleaned = re.sub(r"\s+", " ", raw.strip())
    cleaned = cleaned.replace("–", "-").replace("—", "-")
    return cleaned.upper()


def parse_decimal(raw: str) -> Decimal | None:
    cleaned = raw.strip().replace("\u00a0", "").replace(" ", "").replace(",", ".")
    if not cleaned:
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def parse_int(raw: str) -> int | None:
    cleaned = raw.strip().replace("\u00a0", "").replace(" ", "")
    if not cleaned or not re.fullmatch(r"[+-]?\d+", cleaned):
        return None
    return int(cleaned)


def format_price(value: Decimal) -> str:
    q = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if q == q.to_integral_value():
        return f"{int(q)} ₽"
    return f"{q} ₽"


def format_price_plain(value: Decimal) -> str:
    q = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if q == q.to_integral_value():
        return str(int(q))
    return str(q)


def format_delta_price(delta: Decimal) -> str:
    sign = "+" if delta > 0 else ""
    q = delta.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if q == q.to_integral_value():
        return f"{sign}{int(q)} ₽"
    return f"{sign}{q} ₽"


def format_delta_int(delta: int) -> str:
    return f"+{delta}" if delta > 0 else str(delta)


def read_csv_rows(path: Path, delimiter: str) -> list[tuple[int, list[str]]]:
    if not path.exists():
        raise FileNotFoundError(f"Файл не найден: {path}")

    raw_bytes = path.read_bytes()
    text = None
    for enc in ("utf-8-sig", "cp1251"):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw_bytes.decode("utf-8", errors="replace")

    reader = csv.reader(text.splitlines(), delimiter=delimiter)
    rows: list[tuple[int, list[str]]] = []
    for idx, row in enumerate(reader, start=1):
        if not row or all(not cell.strip() for cell in row):
            continue
        rows.append((idx, row))
    return rows


def is_header_row(row: list[str], numeric_indices: tuple[int, ...]) -> bool:
    joined = " ".join(cell.strip().lower() for cell in row)
    has_marker = any(marker in joined for marker in HEADER_MARKERS)
    if not has_marker:
        return False
    return all(
        idx >= len(row) or parse_decimal(row[idx]) is None
        for idx in numeric_indices
    )


def load_catalog(path: Path, delimiter: str) -> tuple[dict[str, CatalogRow], list[dict]]:
    raw_rows = read_csv_rows(path, delimiter)
    if raw_rows and is_header_row(raw_rows[0][1], (1, 2)):
        raw_rows = raw_rows[1:]

    grouped: dict[str, list[CatalogRow]] = {}
    empty_sku_errors: list[dict] = []

    for line_no, cells in raw_rows:
        padded = cells + [""] * max(0, 3 - len(cells))
        raw_sku, raw_price, raw_stock = padded[0], padded[1], padded[2]
        sku = normalize_sku(raw_sku)
        item = CatalogRow(line_no=line_no, raw_sku=raw_sku, sku=sku)

        if not sku:
            item.errors.append("пустой артикул в каталоге")
            empty_sku_errors.append(
                {
                    "source": "catalog",
                    "sku": "(пусто)",
                    "lines": [line_no],
                    "reason": "пустой артикул в каталоге",
                    "details": f"стр. {line_no}: '{';'.join(cells)}'",
                }
            )
            continue

        if len(cells) < 3:
            item.errors.append(f"ожидалось 3 колонки, получено {len(cells)}")
        else:
            price = parse_decimal(raw_price)
            if price is None or price <= 0:
                item.errors.append("некорректная или пустая цена в каталоге")
            else:
                item.unit_price = price.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

            stock = parse_int(raw_stock)
            if stock is None or stock < 0:
                item.errors.append("некорректный остаток в каталоге")
            else:
                item.unit_stock = stock

        grouped.setdefault(sku, []).append(item)

    catalog: dict[str, CatalogRow] = {}
    errors = list(empty_sku_errors)

    for sku, items in grouped.items():
        bad = [x for x in items if x.errors]
        if bad:
            reasons = "; ".join(f"стр. {x.line_no}: {', '.join(x.errors)}" for x in bad)
            errors.append(
                {
                    "source": "catalog",
                    "sku": sku,
                    "lines": [x.line_no for x in items],
                    "reason": f"ошибка в каталоге ({reasons})",
                    "details": reasons,
                }
            )
            continue

        sigs = {(x.unit_price, x.unit_stock) for x in items}
        if len(sigs) > 1:
            details = "; ".join(
                f"стр. {x.line_no}: цена={format_price(x.unit_price)}, остаток={x.unit_stock} шт"
                for x in items
            )
            errors.append(
                {
                    "source": "catalog",
                    "sku": sku,
                    "lines": [x.line_no for x in items],
                    "reason": "конфликт дублей в каталоге",
                    "details": details,
                }
            )
            continue

        catalog[sku] = items[0]

    return catalog, errors


def parse_price_rows(path: Path, delimiter: str) -> tuple[dict[str, list[PriceRow]], list[dict]]:
    raw_rows = read_csv_rows(path, delimiter)
    if raw_rows and is_header_row(raw_rows[0][1], (2, 3, 4)):
        raw_rows = raw_rows[1:]

    grouped: dict[str, list[PriceRow]] = {}
    empty_sku_errors: list[dict] = []

    for line_no, cells in raw_rows:
        padded = cells + [""] * max(0, 5 - len(cells))
        raw_sku, raw_name, raw_pack_price, raw_pack_size, raw_pack_stock = padded[:5]
        sku = normalize_sku(raw_sku)
        name = re.sub(r"\s+", " ", raw_name.strip())

        row = PriceRow(
            line_no=line_no,
            raw_sku=raw_sku,
            sku=sku,
            name=name,
            raw_pack_price=raw_pack_price.strip(),
            raw_pack_size=raw_pack_size.strip(),
            raw_pack_stock=raw_pack_stock.strip(),
        )

        if not sku:
            empty_sku_errors.append(
                {
                    "source": "price",
                    "sku": "(пусто)",
                    "lines": [line_no],
                    "reason": "пустой артикул в прайсе",
                    "details": f"стр. {line_no}: '{';'.join(cells)}'",
                }
            )
            continue

        if len(cells) < 5:
            row.errors.append(f"ожидалось 5 колонок, получено {len(cells)}")
        else:
            pack_price = parse_decimal(raw_pack_price)
            if not raw_pack_price.strip():
                row.errors.append("пустая цена упаковки")
            elif pack_price is None or pack_price <= 0:
                row.errors.append(f"некорректная цена упаковки ({raw_pack_price.strip()})")

            pack_size = parse_int(raw_pack_size)
            if not raw_pack_size.strip():
                row.errors.append("пустое количество штук в упаковке")
            elif pack_size is None:
                row.errors.append(f"некорректное количество в упаковке ({raw_pack_size.strip()})")
            elif pack_size <= 0:
                row.errors.append(f"нулевое/отрицательное количество штук в упаковке ({pack_size})")

            pack_stock = parse_int(raw_pack_stock)
            if not raw_pack_stock.strip():
                row.errors.append("пустой остаток упаковок")
            elif pack_stock is None or pack_stock < 0:
                row.errors.append(f"некорректный остаток упаковок ({raw_pack_stock.strip()})")

            if not row.errors and pack_price is not None and pack_size is not None and pack_stock is not None:
                row.unit_price = (pack_price / Decimal(pack_size)).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                row.unit_stock = pack_stock * pack_size

        grouped.setdefault(sku, []).append(row)

    return grouped, empty_sku_errors


def compare_datasets(catalog_path: Path, price_path: Path, delimiter: str = ";") -> dict:
    catalog, cat_errors = load_catalog(catalog_path, delimiter)
    grouped_price, price_empty_errors = parse_price_rows(price_path, delimiter)

    new_items: list[dict] = []
    changed_items: list[dict] = []
    unchanged_items: list[dict] = []
    missing_items: list[dict] = []
    identical_dups: list[dict] = []
    review_items: list[dict] = list(cat_errors) + list(price_empty_errors)

    blocked_skus = {err["sku"] for err in cat_errors}

    for sku, rows in grouped_price.items():
        if sku in blocked_skus:
            continue

        bad_rows = [r for r in rows if r.errors]
        if bad_rows:
            details_parts = []
            for r in rows:
                if r.errors:
                    details_parts.append(
                        f"стр. {r.line_no} ({r.name or 'без названия'}): {', '.join(r.errors)} "
                        f"[цена='{r.raw_pack_price}', в_уп='{r.raw_pack_size}', уп='{r.raw_pack_stock}']"
                    )
                else:
                    details_parts.append(
                        f"стр. {r.line_no} ({r.name}): валидна ({format_price(r.unit_price)}, {r.unit_stock} шт)"
                    )
            reason = "; ".join(dict.fromkeys(err for r in bad_rows for err in r.errors))
            review_items.append(
                {
                    "source": "price",
                    "sku": sku,
                    "lines": [r.line_no for r in rows],
                    "reason": reason,
                    "details": " | ".join(details_parts),
                }
            )
            continue

        signatures = {
            (r.name.lower(), r.unit_price, r.unit_stock)
            for r in rows
        }
        if len(signatures) > 1:
            details = " vs ".join(
                f"стр. {r.line_no} ({r.name}: цена/шт={format_price(r.unit_price)}, остаток={r.unit_stock} шт, "
                f"исх: '{r.raw_pack_price};{r.raw_pack_size};{r.raw_pack_stock}')"
                for r in rows
            )
            review_items.append(
                {
                    "source": "price",
                    "sku": sku,
                    "lines": [r.line_no for r in rows],
                    "reason": "конфликтующие дубли (разные значения в прайсе)",
                    "details": details,
                }
            )
            continue

        line_nos = [r.line_no for r in rows]
        if len(rows) > 1:
            identical_dups.append(
                {
                    "sku": sku,
                    "name": rows[0].name,
                    "lines": line_nos,
                    "raw_skus": [r.raw_sku for r in rows],
                }
            )

        rep = rows[0]
        assert rep.unit_price is not None and rep.unit_stock is not None
        publish_status = "доступен для публикации" if rep.unit_stock > 0 else "недоступен для публикации"

        if sku not in catalog:
            new_items.append(
                {
                    "sku": sku,
                    "name": rep.name,
                    "unit_price": rep.unit_price,
                    "unit_stock": rep.unit_stock,
                    "publish_status": publish_status,
                    "price_lines": line_nos,
                }
            )
            continue

        cat = catalog[sku]
        assert cat.unit_price is not None and cat.unit_stock is not None
        price_changed = rep.unit_price != cat.unit_price
        stock_changed = rep.unit_stock != cat.unit_stock

        if price_changed or stock_changed:
            if price_changed and stock_changed:
                change_type = "цена и наличие"
            elif price_changed:
                change_type = "цена"
            else:
                change_type = "наличие"

            changed_items.append(
                {
                    "sku": sku,
                    "name": rep.name,
                    "old_price": cat.unit_price,
                    "new_price": rep.unit_price,
                    "old_stock": cat.unit_stock,
                    "new_stock": rep.unit_stock,
                    "change_type": change_type,
                    "publish_status": publish_status,
                    "catalog_line": cat.line_no,
                    "price_lines": line_nos,
                }
            )
        else:
            unchanged_items.append(
                {
                    "sku": sku,
                    "name": rep.name,
                    "unit_price": rep.unit_price,
                    "unit_stock": rep.unit_stock,
                    "publish_status": publish_status,
                    "catalog_line": cat.line_no,
                    "price_lines": line_nos,
                }
            )

    seen_price_skus = set(grouped_price.keys())
    for sku, cat in catalog.items():
        if sku not in seen_price_skus:
            assert cat.unit_price is not None and cat.unit_stock is not None
            missing_items.append(
                {
                    "sku": sku,
                    "unit_price": cat.unit_price,
                    "unit_stock": cat.unit_stock,
                    "catalog_line": cat.line_no,
                }
            )

    return {
        "new": new_items,
        "changed": changed_items,
        "unchanged": unchanged_items,
        "missing": missing_items,
        "review": review_items,
        "identical_dups": identical_dups,
    }


def format_lines_ref(lines: list[int]) -> str:
    return f"стр. {', '.join(str(n) for n in lines)}"


def render_report(res: dict) -> str:
    lines: list[str] = []
    lines.append("=== ОТЧЁТ ПО ОБРАБОТКЕ ПРАЙСА ===")
    lines.append(
        f"Сводка: новых={len(res['new'])}, изменений={len(res['changed'])}, "
        f"без изменений={len(res['unchanged'])}, на проверку={len(res['review'])}, "
        f"одинаковых дублей={len(res['identical_dups'])}, нет в прайсе={len(res['missing'])}"
    )

    lines.append(f"\n1. Новые позиции ({len(res['new'])}):")
    if res["new"]:
        for item in res["new"]:
            lines.append(
                f"  - {item['sku']} ({item['name']}): {format_price(item['unit_price'])}, "
                f"{item['unit_stock']} шт — {item['publish_status']} "
                f"[прайс {format_lines_ref(item['price_lines'])}]"
            )
    else:
        lines.append("  (нет)")

    lines.append(f"\n2. Изменения цены и/или наличия ({len(res['changed'])}):")
    if res["changed"]:
        for item in res["changed"]:
            p_diff = item["new_price"] - item["old_price"]
            s_diff = item["new_stock"] - item["old_stock"]
            price_txt = (
                f"{format_price(item['old_price'])} -> {format_price(item['new_price'])} ({format_delta_price(p_diff)})"
                if p_diff != 0
                else f"{format_price(item['new_price'])} (без изм.)"
            )
            stock_txt = (
                f"{item['old_stock']} -> {item['new_stock']} шт ({format_delta_int(s_diff)})"
                if s_diff != 0
                else f"{item['new_stock']} шт (без изм.)"
            )
            lines.append(
                f"  - {item['sku']} ({item['name']}) [{item['change_type']}]: "
                f"цена: {price_txt}; остаток: {stock_txt} — {item['publish_status']} "
                f"[каталог стр. {item['catalog_line']}; прайс {format_lines_ref(item['price_lines'])}]"
            )
    else:
        lines.append("  (нет)")

    lines.append(f"\n3. Без изменений ({len(res['unchanged'])}):")
    if res["unchanged"]:
        for item in res["unchanged"]:
            lines.append(
                f"  - {item['sku']} ({item['name']}): {format_price(item['unit_price'])}, "
                f"{item['unit_stock']} шт — {item['publish_status']} "
                f"[каталог стр. {item['catalog_line']}; прайс {format_lines_ref(item['price_lines'])}]"
            )
    else:
        lines.append("  (нет)")

    lines.append(f"\n4. Ошибки и конфликты — на проверку ({len(res['review'])}):")
    if res["review"]:
        for item in res["review"]:
            lines.append(
                f"  - {item['sku']} [{format_lines_ref(item['lines'])}]: "
                f"{item['reason']} -> {item['details']}"
            )
    else:
        lines.append("  (нет)")

    lines.append(f"\n5. Одинаковые дубли — учтены один раз ({len(res['identical_dups'])}):")
    if res["identical_dups"]:
        for dup in res["identical_dups"]:
            raw_repr = ", ".join(repr(s) for s in dup["raw_skus"])
            lines.append(
                f"  - {dup['sku']} ({dup['name']}): {format_lines_ref(dup['lines'])} "
                f"(исходные артикулы: {raw_repr})"
            )
    else:
        lines.append("  (нет)")

    if res["missing"]:
        lines.append(f"\n6. Есть в каталоге, но отсутствуют в новом прайсе ({len(res['missing'])}):")
        for item in res["missing"]:
            lines.append(
                f"  - {item['sku']}: {format_price(item['unit_price'])}, "
                f"{item['unit_stock']} шт [каталог стр. {item['catalog_line']}]"
            )

    return "\n".join(lines)


def write_outputs(res: dict, report_text: str, out_dir: Path, delimiter: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.txt").write_text(report_text + "\n", encoding="utf-8")

    with (out_dir / "result.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=delimiter)
        writer.writerow(
            [
                "артикул",
                "название",
                "статус_сравнения",
                "цена_была",
                "цена_стала",
                "остаток_был",
                "остаток_стал",
                "статус_публикации",
                "строки_прайса",
            ]
        )
        for item in res["new"]:
            writer.writerow(
                [
                    item["sku"],
                    item["name"],
                    "новая позиция",
                    "",
                    format_price_plain(item["unit_price"]),
                    "",
                    item["unit_stock"],
                    item["publish_status"],
                    ",".join(str(n) for n in item["price_lines"]),
                ]
            )
        for item in res["changed"]:
            writer.writerow(
                [
                    item["sku"],
                    item["name"],
                    f"изменение ({item['change_type']})",
                    format_price_plain(item["old_price"]),
                    format_price_plain(item["new_price"]),
                    item["old_stock"],
                    item["new_stock"],
                    item["publish_status"],
                    ",".join(str(n) for n in item["price_lines"]),
                ]
            )
        for item in res["unchanged"]:
            writer.writerow(
                [
                    item["sku"],
                    item["name"],
                    "без изменений",
                    format_price_plain(item["unit_price"]),
                    format_price_plain(item["unit_price"]),
                    item["unit_stock"],
                    item["unit_stock"],
                    item["publish_status"],
                    ",".join(str(n) for n in item["price_lines"]),
                ]
            )

    with (out_dir / "review.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=delimiter)
        writer.writerow(["источник", "артикул", "строки", "причина", "детали"])
        for item in res["review"]:
            writer.writerow(
                [
                    item["source"],
                    item["sku"],
                    ",".join(str(n) for n in item["lines"]),
                    item["reason"],
                    item["details"],
                ]
            )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Сравнение каталога и прайс-листа поставщика (приведение к штукам, дедупликация, валидация)."
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=BASE_DIR / "catalog.csv",
        help="Путь к CSV текущего каталога (по умолчанию catalog.csv).",
    )
    parser.add_argument(
        "--price",
        type=Path,
        default=BASE_DIR / "price.csv",
        help="Путь к CSV прайс-листа поставщика (по умолчанию price.csv).",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=BASE_DIR / "output",
        help="Папка для сохранения report.txt, result.csv и review.csv (по умолчанию output).",
    )
    parser.add_argument(
        "--delimiter",
        default=";",
        help="Разделитель колонок в CSV (по умолчанию ';').",
    )
    parser.add_argument(
        "--no-files",
        action="store_true",
        help="Только вывести отчёт в консоль, не сохранять файлы в --out-dir.",
    )
    return parser.parse_args()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    args = parse_args()
    result = compare_datasets(args.catalog, args.price, delimiter=args.delimiter)
    report_text = render_report(result)
    print(report_text)

    if not args.no_files:
        write_outputs(result, report_text, args.out_dir, delimiter=args.delimiter)
        print(f"\nФайлы сохранены в: {args.out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
