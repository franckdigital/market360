"""Impression d'étiquettes produits (codes-barres) en PDF — planche A4 3 x 8."""
import io

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode import createBarcodeDrawing
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from .barcodes import is_valid_ean13


def _fmt(v):
    return f'{int(v):,}'.replace(',', ' ')


def build_labels_pdf(items, devise='FCFA'):
    """items = [(produit, nb_copies, prix)]"""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    page_w, page_h = A4
    cols, rows = 3, 8
    margin_x, margin_y = 8 * mm, 10 * mm
    w = (page_w - 2 * margin_x) / cols
    h = (page_h - 2 * margin_y) / rows
    i = 0
    for produit, copies, prix in items:
        code = produit.code_barre_principal or produit.code
        for _ in range(max(1, int(copies))):
            col, row = i % cols, (i // cols) % rows
            if i and i % (cols * rows) == 0:
                c.showPage()
            x = margin_x + col * w
            y = page_h - margin_y - (row + 1) * h
            c.setStrokeColorRGB(0.88, 0.9, 0.93)
            c.roundRect(x + 2, y + 2, w - 4, h - 4, 6, stroke=1, fill=0)
            c.setFont('Helvetica-Bold', 8)
            c.setFillColorRGB(0.06, 0.09, 0.16)
            c.drawString(x + 8, y + h - 14, produit.designation[:38])
            c.setFont('Helvetica-Bold', 13)
            c.setFillColorRGB(0.02, 0.37, 0.27)
            c.drawRightString(x + w - 8, y + h - 30, f'{_fmt(prix)} {devise}')
            try:
                kind = 'EAN13' if is_valid_ean13(code) else 'Code128'
                value = code[:12] if kind == 'EAN13' else code
                d = createBarcodeDrawing(kind, value=value, barHeight=12 * mm, humanReadable=True,
                                         **({} if kind == 'EAN13' else {'barWidth': 0.8}))
                scale = min(1, (w - 16) / d.width)
                d.scale(scale, scale)
                renderPDF.draw(d, c, x + 8, y + 6)
            except Exception:
                c.setFont('Helvetica', 8)
                c.drawString(x + 8, y + 12, code)
            i += 1
    c.save()
    return buf.getvalue()
