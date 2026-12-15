"""Generate XLSX reports using openpyxl."""
import io
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter


# ── Стили ────────────────────────────────────────────────────────────────────

_HEADER_FILL   = PatternFill("solid", fgColor="1E3A5F")
_SUMMARY_FILL  = PatternFill("solid", fgColor="D6E4F0")
_ARRIVAL_FILL  = PatternFill("solid", fgColor="D6F0D6")
_DEPART_FILL   = PatternFill("solid", fgColor="F0E6D6")
_HEADER_FONT   = Font(name="Calibri", bold=True, color="FFFFFF", size=10)
_TITLE_FONT    = Font(name="Calibri", bold=True, size=13, color="1E3A5F")
_LABEL_FONT    = Font(name="Calibri", bold=True, size=10)
_NORMAL_FONT   = Font(name="Calibri", size=10)

_THIN   = Side(style="thin",   color="BFBFBF")
_THIN_B = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_CENTER = Alignment(horizontal="center", vertical="center")
_LEFT   = Alignment(horizontal="left",   vertical="center")


def _set_col_widths(ws, widths: list[int]) -> None:
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w


def _header_row(ws, cols: list[str], row: int = 1) -> None:
    for col, title in enumerate(cols, 1):
        cell = ws.cell(row=row, column=col, value=title)
        cell.font      = _HEADER_FONT
        cell.fill      = _HEADER_FILL
        cell.alignment = _CENTER
        cell.border    = _THIN_B


# Защита от CSV/formula injection: supplier/invoice/client/driver names и адреса —
# свободный текст. Excel исполнит ячейку, начинающуюся с = + - @. Префиксуем кавычкой.
_XLSX_FORMULA_TRIGGERS = ("=", "+", "-", "@", "\t", "\r")


def _xlsx_safe(value):
    if isinstance(value, str) and value.startswith(_XLSX_FORMULA_TRIGGERS):
        return "'" + value
    return value


def _cell(ws, row: int, col: int, value, fill=None, bold=False, fmt=None, align=None):
    cell = ws.cell(row=row, column=col, value=_xlsx_safe(value))
    cell.font      = Font(name="Calibri", bold=bold, size=10)
    cell.alignment = align or _LEFT
    cell.border    = _THIN_B
    if fill:
        cell.fill = fill
    if fmt:
        cell.number_format = fmt
    return cell


# ── Отчёт водителя (доставленные заявки) ───────────────────────────────────────

# Виды заявок (order_service OrderKind) в порядке секций отчёта.
ORDER_KIND_SECTIONS = (
    ("individual", "Физические лица",  "Физ"),
    ("company",    "Юридические лица", "Юр"),
    ("ttn_l",      "ТТН-Л",            "Л"),
)
_KIND_SHORT_RU = {code: short for code, _, short in ORDER_KIND_SECTIONS}
# Вид может быть пустым (старые заявки) — такие строки не выбрасываем, иначе
# сумма секций перестанет сходиться с общим объёмом отчёта.
_OTHER_SECTION = ("Прочие", "—")


def _driver_report_sections(orders: list[dict]) -> list[tuple[str, list[dict]]]:
    """Заявки по видам; пустые секции не возвращаются."""
    buckets: dict[str, list[dict]] = {code: [] for code, _, _ in ORDER_KIND_SECTIONS}
    other: list[dict] = []
    for o in orders:
        code = str(o.get("order_kind") or "")
        (buckets[code] if code in buckets else other).append(o)

    sections = [(title, buckets[code]) for code, title, _ in ORDER_KIND_SECTIONS if buckets[code]]
    if other:
        sections.append((_OTHER_SECTION[0], other))
    return sections


def _volume_sum(orders: list[dict]) -> float:
    total = 0.0
    for o in orders:
        try:
            total += float(o.get("volume_delivered") or 0)
        except (TypeError, ValueError):
            continue
    return round(total, 2)


def driver_report_xlsx(report: dict) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Отчёт водителя"
    ws.sheet_view.showGridLines = False

    # Title
    ws.merge_cells("A1:I1")
    title_cell = ws["A1"]
    title_cell.value = "Отчёт водителя — доставленные заявки"
    title_cell.font  = _TITLE_FONT
    title_cell.alignment = _CENTER

    ws.merge_cells("A2:I2")
    period = ws["A2"]
    period.value = (
        f"Период: {_fmt(report['period_from'])} — {_fmt(report['period_to'])}"
    )
    period.font      = Font(name="Calibri", size=10, italic=True)
    period.alignment = _CENTER

    ws.row_dimensions[1].height = 24
    ws.row_dimensions[2].height = 18

    # Summary KPIs
    kpi_row = 4
    kpis = [
        ("Доставлено заявок", report["total_orders"]),
        ("Объём, л",          report["total_volume_delivered"]),
    ]
    ws.merge_cells(f"A{kpi_row}:I{kpi_row}")
    hdr = ws[f"A{kpi_row}"]
    hdr.value     = "Итоги"
    hdr.font      = _LABEL_FONT
    hdr.fill      = _SUMMARY_FILL
    hdr.alignment = _LEFT
    hdr.border    = _THIN_B

    for i, (label, value) in enumerate(kpis):
        r = kpi_row + 1 + i
        _cell(ws, r, 1, label, fill=_SUMMARY_FILL, bold=True)
        ws.merge_cells(f"B{r}:I{r}")
        val_cell = _cell(ws, r, 2, value)
        val_cell.alignment = _LEFT

    # Orders table
    orders = report.get("orders", [])
    tbl_start = kpi_row + 1 + len(kpis) + 2
    ws.merge_cells(f"A{tbl_start}:I{tbl_start}")
    hdr2 = ws[f"A{tbl_start}"]
    hdr2.value     = f"Заявки за период ({len(orders)})"
    hdr2.font      = _LABEL_FONT
    hdr2.fill      = _SUMMARY_FILL
    hdr2.alignment = _LEFT
    hdr2.border    = _THIN_B

    col_hdr = tbl_start + 1
    _header_row(ws, ["Дата доставки", "Заявка №", "Вид", "№ ТТН", "Топливо", "Объём (л)",
                     "Адрес", "Комментарий", "Отгрузил"],
                row=col_hdr)

    # Секции по виду заявки (правки заказчика 2026-09-02): физлица, юрлица,
    # ТТН-Л — у каждой подытог по объёму, общий итог в конце.
    r = col_hdr
    for section_title, section_orders in _driver_report_sections(orders):
        r += 1
        ws.merge_cells(f"A{r}:I{r}")
        sec = ws[f"A{r}"]
        sec.value     = f"{section_title} ({len(section_orders)})"
        sec.font      = _LABEL_FONT
        sec.fill      = _SUMMARY_FILL
        sec.alignment = _LEFT
        sec.border    = _THIN_B

        for o in section_orders:
            r += 1
            _cell(ws, r, 1, _fmt(o.get("delivered_at")), fill=_ARRIVAL_FILL)
            _cell(ws, r, 2, o.get("order_number", ""), fill=_ARRIVAL_FILL)
            _cell(ws, r, 3, _KIND_SHORT_RU.get(str(o.get("order_kind") or ""), _OTHER_SECTION[1]),
                  fill=_ARRIVAL_FILL)
            _cell(ws, r, 4, o.get("ttn_number") or "—", fill=_ARRIVAL_FILL)
            _cell(ws, r, 5, o.get("fuel_label") or o.get("fuel_type", ""), fill=_ARRIVAL_FILL)
            _cell(ws, r, 6, float(o["volume_delivered"]) if o.get("volume_delivered") else "—",
                  fill=_ARRIVAL_FILL, fmt="#,##0.00")
            _cell(ws, r, 7, o.get("delivery_address", ""), fill=_ARRIVAL_FILL)
            _cell(ws, r, 8, o.get("comment") or "", fill=_ARRIVAL_FILL)
            _cell(ws, r, 9, o.get("seller_title") or "—", fill=_ARRIVAL_FILL)

        r += 1
        _cell(ws, r, 1, f"Итого: {section_title}", fill=_SUMMARY_FILL, bold=True)
        _cell(ws, r, 6, _volume_sum(section_orders), fill=_SUMMARY_FILL, bold=True, fmt="#,##0.00")

    r += 1
    _cell(ws, r, 1, "Итого по всем видам, л", fill=_SUMMARY_FILL, bold=True)
    _cell(ws, r, 6, _volume_sum(orders), fill=_SUMMARY_FILL, bold=True, fmt="#,##0.00")

    # Шапка таблицы остаётся видимой при прокрутке.
    ws.freeze_panes = ws.cell(row=col_hdr + 1, column=1)
    _set_col_widths(ws, [18, 16, 8, 22, 18, 14, 44, 40, 24])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ── Складской отчёт ──────────────────────────────────────────────────────────

TX_TYPE_RU = {"arrival": "Приход", "departure": "Расход"}


def inventory_report_xlsx(report: dict) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Складской отчёт"
    ws.sheet_view.showGridLines = False

    # Title
    ws.merge_cells("A1:J1")
    title_cell = ws["A1"]
    title_cell.value = "Сводный складской отчёт"
    title_cell.font  = _TITLE_FONT
    title_cell.alignment = _CENTER

    ws.merge_cells("A2:J2")
    period_cell = ws["A2"]
    fuel_filter = report.get("fuel_type_filter")
    period_cell.value = (
        f"Период: {_fmt(report['period_from'])} — {_fmt(report['period_to'])}"
        + (f"  |  Вид топлива: {fuel_filter}" if fuel_filter else "")
    )
    period_cell.font      = Font(name="Calibri", size=10, italic=True)
    period_cell.alignment = _CENTER
    ws.row_dimensions[1].height = 24
    ws.row_dimensions[2].height = 18

    # Summary table
    row = 4
    ws.merge_cells(f"A{row}:J{row}")
    sh = ws[f"A{row}"]
    sh.value     = "Сводка по видам топлива"
    sh.font      = _LABEL_FONT
    sh.fill      = _SUMMARY_FILL
    sh.alignment = _LEFT
    sh.border    = _THIN_B

    row += 1
    _header_row(ws, ["Вид топлива", "Остаток нач.", "Приход", "Расход", "из них — в бак", "Остаток кон."],
                row=row)
    for s in report.get("summary", []):
        row += 1
        _cell(ws, row, 1, s["fuel_label"])
        _cell(ws, row, 2, s["opening_balance"], fmt="#,##0.00")
        _cell(ws, row, 3, s["total_arrivals"],  fmt="#,##0.00", fill=_ARRIVAL_FILL)
        _cell(ws, row, 4, s["total_departures"], fmt="#,##0.00", fill=_DEPART_FILL)
        _cell(ws, row, 5, s.get("total_tank_refuel", 0.0), fmt="#,##0.00", fill=_DEPART_FILL)
        _cell(ws, row, 6, s["closing_balance"],  fmt="#,##0.00")

    # Итоги по водителям (правки 2026-07-14): всего взял / из них в бак
    drivers = report.get("driver_summary", [])
    if drivers:
        row += 2
        ws.merge_cells(f"A{row}:J{row}")
        dh0 = ws[f"A{row}"]
        dh0.value     = "Итоги по водителям"
        dh0.font      = _LABEL_FONT
        dh0.fill      = _SUMMARY_FILL
        dh0.alignment = _LEFT
        dh0.border    = _THIN_B
        row += 1
        _header_row(ws, ["Водитель", "Взял всего (л)", "из них — в бак (л)"], row=row)
        for d in drivers:
            row += 1
            _cell(ws, row, 1, d.get("driver_name") or "—")
            _cell(ws, row, 2, float(d.get("total_taken", 0)), fmt="#,##0.00")
            _cell(ws, row, 3, float(d.get("total_tank_refuel", 0)), fmt="#,##0.00", fill=_DEPART_FILL)

    # Transactions table
    row += 2
    ws.merge_cells(f"A{row}:J{row}")
    dh = ws[f"A{row}"]
    dh.value     = f"Детализация операций ({len(report.get('transactions', []))})"
    dh.font      = _LABEL_FONT
    dh.fill      = _SUMMARY_FILL
    dh.alignment = _LEFT
    dh.border    = _THIN_B

    row += 1
    _header_row(ws, ["Дата", "Тип", "Топливо", "Объём (л)",
                      "Заявка №", "№ ТТН", "Клиент", "Водитель", "Поставщик / Накладная", "Отгрузил"],
                row=row)
    for tx in report.get("transactions", []):
        row += 1
        fill = _ARRIVAL_FILL if tx["type"] == "arrival" else _DEPART_FILL
        tx_label = TX_TYPE_RU.get(tx["type"], tx["type"])
        if tx.get("expense_kind") == "tank_refuel":
            tx_label = "Расход — в бак"
        elif tx.get("expense_kind") == "other":
            tx_label = "Расход — иное"
        _cell(ws, row, 1, _fmt(tx.get("transaction_date")),   fill=fill)
        _cell(ws, row, 2, tx_label, fill=fill)
        _cell(ws, row, 3, tx.get("fuel_label", tx.get("fuel_type", "")), fill=fill)
        _cell(ws, row, 4, float(tx.get("volume", 0)), fill=fill, fmt="#,##0.00")
        _cell(ws, row, 5, tx.get("order_number") or "—", fill=fill)
        # ТТН есть только у расходов по заявкам (приход/в бак/иное — прочерк).
        _cell(ws, row, 6, tx.get("ttn_number") or "—", fill=fill)
        _cell(ws, row, 7, tx.get("client_name") or "—",  fill=fill)
        _cell(ws, row, 8, tx.get("driver_name") or "—",  fill=fill)
        supplier = tx.get("supplier_name") or ""
        invoice  = tx.get("invoice_number") or ""
        _cell(ws, row, 9, f"{supplier} {invoice}".strip() or "—", fill=fill)
        _cell(ws, row, 10, tx.get("seller_title") or "—", fill=fill)

    _set_col_widths(ws, [18, 10, 16, 14, 16, 22, 22, 22, 24, 24])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _fmt(val) -> str:
    if val is None:
        return "—"
    if isinstance(val, str):
        try:
            val = datetime.fromisoformat(val.replace("Z", "+00:00"))
        except ValueError:
            return val
    if isinstance(val, datetime):
        return val.strftime("%d.%m.%Y %H:%M")
    return str(val)
