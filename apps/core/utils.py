from decimal import ROUND_HALF_UP, Decimal

D0 = Decimal('0')


def dec(v, default='0'):
    if v is None or v == '':
        return Decimal(default)
    return v if isinstance(v, Decimal) else Decimal(str(v))


def money(v):
    """Arrondi au franc CFA (pas de centimes)."""
    return dec(v).quantize(Decimal('1'), rounding=ROUND_HALF_UP)


def qty(v):
    return dec(v).quantize(Decimal('0.001'), rounding=ROUND_HALF_UP)
