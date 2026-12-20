"""Service unique de mouvement de stock : toute variation passe par ici (traçabilité)."""
from decimal import Decimal

from django.db import transaction

from apps.core.exceptions import BusinessError
from apps.core.utils import D0, dec

from .models import Lot, MouvementStock, Stock


def _get_stock(produit, magasin):
    stock, _ = Stock.objects.select_for_update().get_or_create(produit=produit, magasin=magasin)
    return stock


@transaction.atomic
def mouvement(produit, magasin, delta, type_mvt, user=None, cout=None, reference='', motif='', lot=None,
              controle_negatif=True):
    from apps.organisation.models import Parametres
    delta = dec(delta)
    stock = _get_stock(produit, magasin)
    avant = stock.quantite
    apres = avant + delta
    if controle_negatif and delta < 0 and apres < 0 and not Parametres.get().autoriser_stock_negatif:
        raise BusinessError(f'Stock insuffisant pour « {produit} » (disponible : {avant}).', code='stock_insuffisant')
    stock.quantite = apres
    stock.save(update_fields=['quantite', 'updated_at'])
    return MouvementStock.objects.create(
        produit=produit, magasin=magasin, type=type_mvt, quantite=delta, quantite_avant=avant, quantite_apres=apres,
        cout_unitaire=cout if cout is not None else produit.prix_achat, lot=lot, reference=reference,
        motif=motif[:255], user=user,
    )


@transaction.atomic
def entree(produit, magasin, quantite, type_mvt, user=None, cout=None, reference='', motif='',
           numero_lot='', date_peremption=None, reception=None):
    quantite = dec(quantite)
    lot = None
    if quantite > 0 and (numero_lot or date_peremption or produit.gere_lots or produit.gere_peremption):
        lot = Lot.objects.create(produit=produit, magasin=magasin, numero_lot=numero_lot or '',
                                 date_peremption=date_peremption, quantite_initiale=quantite,
                                 quantite_restante=quantite, reception=reception)
    return mouvement(produit, magasin, quantite, type_mvt, user=user, cout=cout, reference=reference,
                     motif=motif, lot=lot)


@transaction.atomic
def sortie(produit, magasin, quantite, type_mvt, user=None, reference='', motif='', lot=None,
           controle_negatif=True):
    """Sortie de stock. Consomme les lots en FEFO (premier périmé, premier sorti) si le produit est suivi par lot."""
    quantite = dec(quantite)
    if quantite <= 0:
        return []
    mouvements = []
    if lot is not None:
        lot = Lot.objects.select_for_update().get(pk=lot.pk)
        lot.quantite_restante = max(lot.quantite_restante - quantite, D0)
        if lot.quantite_restante == 0:
            lot.statut = 'epuise' if type_mvt == 'vente' else lot.statut
        lot.save()
        return [mouvement(produit, magasin, -quantite, type_mvt, user=user, reference=reference, motif=motif,
                          lot=lot, controle_negatif=controle_negatif)]
    reste = quantite
    if produit.gere_lots or produit.gere_peremption:
        lots = (Lot.objects.select_for_update()
                .filter(produit=produit, magasin=magasin, statut='actif', quantite_restante__gt=0)
                .order_by('date_peremption', 'id'))
        for l in lots:
            if reste <= 0:
                break
            pris = min(l.quantite_restante, reste)
            l.quantite_restante -= pris
            if l.quantite_restante == 0:
                l.statut = 'epuise'
            l.save()
            mouvements.append(mouvement(produit, magasin, -pris, type_mvt, user=user, reference=reference,
                                        motif=motif, lot=l, controle_negatif=controle_negatif))
            reste -= pris
    if reste > 0:
        mouvements.append(mouvement(produit, magasin, -reste, type_mvt, user=user, reference=reference, motif=motif,
                                    controle_negatif=controle_negatif))
    return mouvements


def stock_disponible(produit, magasin_id):
    s = Stock.objects.filter(produit=produit, magasin_id=magasin_id).first()
    return s.quantite if s else Decimal('0')


def reserver(produit, magasin, quantite, liberer=False):
    with transaction.atomic():
        stock = _get_stock(produit, magasin)
        q = dec(quantite)
        stock.quantite_reservee = max(stock.quantite_reservee + (-q if liberer else q), D0)
        stock.save(update_fields=['quantite_reservee', 'updated_at'])
