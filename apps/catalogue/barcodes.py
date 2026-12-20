"""Génération et validation des codes-barres."""
from apps.core.models import next_reference


def ean_checksum(digits12):
    total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(digits12))
    return str((10 - total % 10) % 10)


def is_valid_ean13(code):
    return len(code) == 13 and code.isdigit() and ean_checksum(code[:12]) == code[12]


def detect_type(code):
    if code.isdigit():
        if len(code) == 13:
            return 'EAN13'
        if len(code) == 8:
            return 'EAN8'
        if len(code) == 12:
            return 'UPC'
    return 'CODE128'


def generate_internal_ean13():
    """EAN-13 interne : préfixe 20 (réservé usage interne GS1) + séquence + clé."""
    from .models import CodeBarre
    while True:
        ref = next_reference('EAN-INT', width=10)
        body = '20' + ref.split('-')[-1][-10:]
        code = body + ean_checksum(body)
        if not CodeBarre.objects.filter(code=code).exists():
            return code


def generate_product_code():
    return next_reference('PRD', width=6)
