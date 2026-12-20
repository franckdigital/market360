from django.db.models import Q

from .models import CodeBarre, Produit


def find_by_code(code):
    """Retourne (produit, quantite_par_scan) à partir d'un code-barres, QR ou code interne."""
    code = (code or '').strip()
    if not code:
        return None, 1
    cb = CodeBarre.objects.select_related('produit').filter(code=code).first()
    if cb:
        return cb.produit, cb.quantite
    # Codes EAN-13 lus sans le zéro initial (UPC-A) et inversement
    alt = code[1:] if len(code) == 13 and code.startswith('0') else ('0' + code if len(code) == 12 else None)
    if alt:
        cb = CodeBarre.objects.select_related('produit').filter(code=alt).first()
        if cb:
            return cb.produit, cb.quantite
    p = Produit.objects.filter(Q(code__iexact=code)).first()
    return p, 1
