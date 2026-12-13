from datetime import datetime
from itertools import islice

from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

MAX_ROWS = 50000
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _cell(v):
    if isinstance(v, datetime):
        return timezone.localtime(v).replace(tzinfo=None) if timezone.is_aware(v) else v
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v                      # stop Excel treating user text as a formula
    return v


def xlsx_response(request, name, headers, rows, what, *, extra_sheets=(), max_rows=MAX_ROWS):
    from apps.audit.services import log
    wb = Workbook()
    ws = wb.active
    ws.title = name[:30]
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True)
    n = 0
    for row in islice(rows, max_rows):
        ws.append([_cell(v) for v in row])
        n += 1
    ws.freeze_panes = "A2"
    for i, h in enumerate(headers, 1):
        column = get_column_letter(i)
        width = max([len(str(h))] + [len(str(c.value or "")) for c in ws[column][1:60]])
        ws.column_dimensions[column].width = min(width + 2, 50)
    for sheet_name, sheet_headers, sheet_rows in extra_sheets:
        sheet = wb.create_sheet(sheet_name[:31])
        sheet.append(sheet_headers)
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for row in islice(sheet_rows, max_rows):
            sheet.append([_cell(v) for v in row])
        sheet.freeze_panes = "A2"
        for i, header in enumerate(sheet_headers, 1):
            column = get_column_letter(i)
            width = max([len(str(header))] + [
                len(str(cell.value or "")) for cell in sheet[column][1:60]])
            sheet.column_dimensions[column].width = min(width + 2, 50)
    log(request, "EXPORT", None, f"Exported {what} ({n} rows)", rows=n, query=request.META.get("QUERY_STRING", "")[:200])
    resp = HttpResponse(content_type=XLSX)
    resp["Content-Disposition"] = f'attachment; filename="{name}-{timezone.localdate()}.xlsx"'
    wb.save(resp)
    return resp
