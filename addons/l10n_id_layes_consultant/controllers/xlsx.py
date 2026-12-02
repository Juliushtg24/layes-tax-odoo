# -*- coding: utf-8 -*-
"""Ekspor tabel sederhana ke Excel untuk lampiran (umur piutang/hutang, penyusutan, 1721-A1)."""
import io

import xlsxwriter

from odoo.http import request
from odoo.http.stream import content_disposition

XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def xlsx_response(filename, title, subtitle, columns, rows, totals=None):
    """columns: [(label, kind, width)] dengan kind 'text' | 'money' | 'int' | 'date'.
    rows/totals: list nilai sesuai urutan kolom (None = sel kosong)."""
    buffer = io.BytesIO()
    book = xlsxwriter.Workbook(buffer, {'in_memory': True})
    sheet = book.add_worksheet(title[:31])
    bold = book.add_format({'bold': True})
    fmt = {
        'text': book.add_format({'valign': 'top'}),
        'money': book.add_format({'num_format': '#,##0;(#,##0);"-"'}),
        'int': book.add_format({'num_format': '0'}),
        'date': book.add_format({'num_format': 'dd/mm/yyyy'}),
    }
    head = book.add_format({'bold': True, 'bg_color': '#0d3061', 'font_color': '#ffffff', 'text_wrap': True,
                            'valign': 'vcenter', 'border': 1})
    total_fmt = {k: book.add_format({'bold': True, 'top': 1, **({'num_format': f.num_format} if f.num_format else {})})
                 for k, f in fmt.items()}

    sheet.write(0, 0, title, book.add_format({'bold': True, 'font_size': 14}))
    sheet.write(1, 0, subtitle)
    for col, (label, _kind, width) in enumerate(columns):
        sheet.set_column(col, col, width)
        sheet.write(3, col, label, head)
    sheet.set_row(3, 30)
    sheet.freeze_panes(4, 1)
    row = 4
    for values in rows:
        for col, value in enumerate(values):
            if value is not None:
                kind = columns[col][1]
                if kind == 'date':
                    sheet.write_datetime(row, col, value, fmt['date'])
                else:
                    sheet.write(row, col, value, fmt[kind])
        row += 1
    if totals:
        for col, value in enumerate(totals):
            kind = columns[col][1]
            sheet.write(row, col, value if value is not None else '', total_fmt['text' if kind == 'date' else kind])
        sheet.write(row, 0, totals[0] or 'Total', bold)
    book.close()
    return request.make_response(buffer.getvalue(), [('Content-Type', XLSX),
                                                     ('Content-Disposition', content_disposition(filename))])
