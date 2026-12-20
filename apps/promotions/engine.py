"""
Moteur de prix : prix magasin + meilleure promotion applicable.
Le serveur recalcule toujours les prix (le client POS n'est jamais cru sur parole).
"""
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone

from apps.core.utils import D0, dec, money

NIVEAU_RANG = {'bronze': 0, 'argent': 1, 'or': 2, 'platine': 3}


def prix_base(produit, magasin_id=None):
    if magasin_id:
        pm = next((p for p in produit.prix_magasins.all() if p.magasin_id == int(magasin_id)), None)
        if pm:
            return dec(pm.prix_vente)
    return dec(produit.prix_vente)


def promotions_actives(magasin_id=None, at=None):
    from .models import Promotion
    at = at or timezone.localtime()
    qs = (Promotion.objects.filter(actif=True, date_debut__lte=at.date(), date_fin__gte=at.date())
          .prefetch_related('produits', 'categories', 'magasins'))
    if magasin_id:
        qs = qs.filter(Q(magasins__isnull=True) | Q(magasins=magasin_id)).distinct()
    result = []
    for p in qs:
        if p.jours and at.weekday() not in p.jours:
            continue
        if p.heure_debut and at.time() < p.heure_debut:
            continue
        if p.heure_fin and at.time() > p.heure_fin:
            continue
        result.append(p)
    return result


def _eligible(promo, produit, client):
    if promo.portee == 'produits' and produit.id not in {x.id for x in promo.produits.all()}:
        return False
    if promo.portee == 'categories':
        cats = {c.id for c in promo.categories.all()}
        if produit.categorie_id not in cats and getattr(produit.categorie, 'parent_id', None) not in cats:
            return False
    if promo.cible != 'tous' and not client:  # toute offre ciblée exige un client identifié
        return False
    if promo.cible == 'niveau':
        if not client or NIVEAU_RANG.get(client.niveau, 0) < NIVEAU_RANG.get(promo.niveau_min or 'bronze', 0):
            return False
    return True


def remise_promotion(promo, base, quantite):
    q = dec(quantite)
    if q < dec(promo.quantite_min or 1):
        return D0
    v = dec(promo.valeur)
    if promo.type in ('pourcentage', 'quantite'):
        return money(base * q * v / Decimal(100))
    if promo.type == 'montant_fixe':
        return money(min(v, base) * q)
    if promo.type == 'prix_special':
        return money(max(base - v, D0) * q)
    if promo.type == 'x_achetes_y_offerts':
        groupe = promo.quantite_achetee + promo.quantite_offerte
        if groupe <= 0:
            return D0
        gratuits = int(q // groupe) * promo.quantite_offerte
        return money(base * gratuits)
    return D0


def calculer_prix(produit, quantite=1, magasin_id=None, client=None, promos=None):
    """Retourne dict(prix_unitaire, remise, promotion, libelle, prix_promo_unitaire)."""
    base = prix_base(produit, magasin_id)
    promos = promos if promos is not None else promotions_actives(magasin_id)
    best, best_remise = None, D0
    for p in promos:
        if not _eligible(p, produit, client):
            continue
        r = remise_promotion(p, base, quantite)
        if r > best_remise or (r == best_remise and best and p.priorite > best.priorite and r > 0):
            best, best_remise = p, r
    # Prix promotionnel unitaire « affiché » (pour 1 unité ou le palier minimum)
    prix_promo = None
    if best and best.type in ('pourcentage', 'montant_fixe', 'prix_special', 'quantite'):
        prix_promo = money(base - remise_promotion(best, base, max(dec(best.quantite_min), Decimal(1))) /
                           max(dec(best.quantite_min), Decimal(1)))
    return {
        'prix_unitaire': base,
        'remise': best_remise,
        'promotion': best,
        'libelle': best.nom if best else None,
        'prix_promo_unitaire': prix_promo,
    }


def prix_promo_affiche(produit, magasin_id=None, promos=None):
    """Prix promotionnel à 1 unité pour la fiche produit (None si aucune promo)."""
    base = prix_base(produit, magasin_id)
    promos = promos if promos is not None else promotions_actives(magasin_id)
    best = None
    for p in promos:
        if p.type == 'x_achetes_y_offerts' or not _eligible(p, produit, None) or p.cible != 'tous':
            continue
        r = remise_promotion(p, base, max(dec(p.quantite_min), Decimal(1))) / max(dec(p.quantite_min), Decimal(1))
        if best is None or r > best[1]:
            best = (p, r)
    if not best or best[1] <= 0:
        return None, None
    return money(base - best[1]), best[0]
