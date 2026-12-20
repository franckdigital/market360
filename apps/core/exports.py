"""Génération des documents exportables (Excel & PDF)."""
import io
from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone


def resolve(obj, path):
    if path == '__str__':
        return str(obj)
    val = obj
    for part in path.split('.'):
        if val is None:
            return ''
        disp = getattr(val, f'get_{part}_display', None)
        val = disp() if callable(disp) else getattr(val, part, '')
        if callable(val):
            val = val()
    if isinstance(val, datetime):
        return timezone.localtime(val).strftime('%d/%m/%Y %H:%M') if timezone.is_aware(val) else val.strftime('%d/%m/%Y %H:%M')
    if isinstance(val, date):
        return val.strftime('%d/%m/%Y')
    if isinstance(val, bool):
        return 'Oui' if val else 'Non'
    if isinstance(val, Decimal):
        return float(val)
    return '' if val is None else val


def build_xlsx(title, headers, rows):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = title[:30]
    ws.append([f'Market360 — {title}'])
    ws['A1'].font = Font(bold=True, size=14, color='065F46')
    ws.append([f'Généré le {timezone.localtime():%d/%m/%Y à %H:%M}'])
    ws['A2'].font = Font(italic=True, size=9, color='64748B')
    ws.append([])
    ws.append(headers)
    fill = PatternFill('solid', fgColor='059669')
    for col in range(1, len(headers) + 1):
        c = ws.cell(row=4, column=col)
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = fill
        c.alignment = Alignment(horizontal='center', vertical='center')
    for r in rows:
        ws.append(list(r))
    for i, h in enumerate(headers, start=1):
        width = max([len(str(h))] + [len(str(r[i - 1])) for r in rows[:300]]) + 2
        ws.column_dimensions[get_column_letter(i)].width = min(max(width, 10), 50)
    ws.freeze_panes = 'A5'
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def fmt_cell(v):
    if isinstance(v, float):
        return f'{v:,.0f}'.replace(',', ' ') if v == int(v) else f'{v:,.2f}'.replace(',', ' ')
    return str(v)


def build_pdf(title, headers, rows, landscape_mode=None, subtitle=None):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    if landscape_mode is None:
        landscape_mode = len(headers) > 6
    pagesize = landscape(A4) if landscape_mode else A4
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=pagesize, leftMargin=12 * mm, rightMargin=12 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm, title=title)
    styles = getSampleStyleSheet()
    cell = ParagraphStyle('cell', parent=styles['Normal'], fontSize=7.5, leading=9)
    head = ParagraphStyle('head', parent=cell, textColor=colors.white, fontName='Helvetica-Bold')
    story = [
        Paragraph(f'<font color="#065f46"><b>Market360</b></font> — {title}', styles['Title']),
        Paragraph(subtitle or f'Généré le {timezone.localtime():%d/%m/%Y à %H:%M}', styles['Italic']),
        Spacer(1, 6 * mm),
    ]
    data = [[Paragraph(str(h), head) for h in headers]]
    data += [[Paragraph(fmt_cell(v), cell) for v in r] for r in rows]
    table = Table(data, repeatRows=1)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#059669')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f8fafc')]),
        ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#e2e8f0')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 3), ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]))
    story.append(table)
    doc.build(story)
    return buf.getvalue()


def build_document_pdf(title, reference, infos, headers, rows, totaux=None, notes=None):
    """Document commercial (bon de commande, bon de réception, rapport de clôture…)."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from apps.organisation.models import Parametres
    p = Parametres.get()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm,
                            bottomMargin=12 * mm, title=f'{title} {reference}')
    ss = getSampleStyleSheet()
    small = ParagraphStyle('s', parent=ss['Normal'], fontSize=8, leading=10, textColor=colors.HexColor('#475569'))
    cell = ParagraphStyle('c', parent=ss['Normal'], fontSize=8, leading=10)
    head = ParagraphStyle('h', parent=cell, textColor=colors.white, fontName='Helvetica-Bold')
    header = Table([[
        Paragraph(f'<font size=16 color="#065f46"><b>{p.nom_enseigne}</b></font><br/>'
                  f'<font size=8 color="#64748b">{p.adresse or ""} {p.telephone or ""}<br/>'
                  f'NCC : {p.ncc or "—"} · RCCM : {p.rccm or "—"}</font>', ss['Normal']),
        Paragraph(f'<para align="right"><font size=14><b>{title}</b></font><br/>'
                  f'<font size=10 color="#059669"><b>{reference}</b></font></para>', ss['Normal']),
    ]], colWidths=[100 * mm, 82 * mm])
    story = [header, Spacer(1, 6 * mm)]
    if infos:
        info_rows, pair = [], []
        for k, v in infos:
            pair += [Paragraph(f'<b>{k}</b>', small), Paragraph(str(v or '—'), cell)]
            if len(pair) == 4:
                info_rows.append(pair)
                pair = []
        if pair:
            info_rows.append(pair + [''] * (4 - len(pair)))
        t = Table(info_rows, colWidths=[30 * mm, 61 * mm, 30 * mm, 61 * mm])
        t.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f8fafc')),
                               ('BOX', (0, 0), (-1, -1), 0.25, colors.HexColor('#e2e8f0')),
                               ('VALIGN', (0, 0), (-1, -1), 'TOP')]))
        story += [t, Spacer(1, 5 * mm)]
    data = [[Paragraph(str(h), head) for h in headers]] + [[Paragraph(fmt_cell(v), cell) for v in r] for r in rows]
    t = Table(data, repeatRows=1)
    t.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#059669')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f8fafc')]),
        ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#e2e8f0')),
    ]))
    story.append(t)
    if totaux:
        story.append(Spacer(1, 4 * mm))
        tt = Table([[Paragraph(f'<b>{k}</b>', cell), Paragraph(f'<para align="right"><b>{fmt_cell(v)}</b></para>', cell)]
                    for k, v in totaux], colWidths=[50 * mm, 40 * mm], hAlign='RIGHT')
        tt.setStyle(TableStyle([('LINEABOVE', (0, -1), (-1, -1), 0.8, colors.HexColor('#059669'))]))
        story.append(tt)
    if notes:
        story += [Spacer(1, 5 * mm), Paragraph(notes, small)]
    story += [Spacer(1, 14 * mm), Table([[Paragraph('Visa émetteur', small), Paragraph('Visa responsable', small)]],
                                         colWidths=[91 * mm, 91 * mm])]
    doc.build(story)
    return buf.getvalue()


def pdf_response(content, filename):
    from django.http import HttpResponse
    resp = HttpResponse(content, content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="{filename}"'
    return resp
