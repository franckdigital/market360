"""
Prévision intelligente des stocks.

Méthode (robuste et explicable, sans dépendance lourde) :
  • demande journalière = moyenne pondérée (7 derniers jours ×2, 8-28 jours ×1) des ventes validées ;
  • tendance = ventes 7 j / moyenne hebdomadaire sur 28 j ;
  • couverture = stock disponible / demande journalière ;
  • point de commande = demande × (délai fournisseur + stock de sécurité) ;
  • quantité suggérée = objectif de couverture (délai + 14 j, plafonné au stock max) − stock − commandes en cours.
"""
from datetime import timedelta
from decimal import Decimal

from django.db.models import Q, Sum
from django.utils import timezone

JOURS_SECURITE = 3
JOURS_COUVERTURE = 14


def ventes_par_produit(magasin_id, debut, fin=None, produits=None):
    from apps.ventes.models import LigneVente
    qs = LigneVente.objects.filter(vente__statut='validee', vente__validated_at__date__gte=debut)
    if fin:
        qs = qs.filter(vente__validated_at__date__lte=fin)
    if magasin_id:
        qs = qs.filter(vente__magasin_id=magasin_id)
    if produits is not None:
        qs = qs.filter(produit__in=produits)
    return {r['produit']: float(r['q'] or 0) for r in qs.values('produit').annotate(q=Sum('quantite'))}


def commandes_en_cours(magasin_id):
    from apps.achats.models import LigneCommande
    qs = LigneCommande.objects.filter(commande__statut__in=['valide', 'envoye', 'partiel'])
    if magasin_id:
        qs = qs.filter(commande__magasin_id=magasin_id)
    res = {}
    for l in qs.only('produit_id', 'quantite', 'quantite_recue'):
        res[l.produit_id] = res.get(l.produit_id, 0) + float(l.reliquat)
    return res


def analyser(magasin_id=None, fournisseur_id=None, produits=None):
    from apps.catalogue.models import Produit
    from apps.stocks.models import Stock
    today = timezone.localdate()
    qs = Produit.objects.filter(actif=True).select_related('fournisseur_principal', 'categorie', 'unite')
    if fournisseur_id:
        qs = qs.filter(fournisseur_principal_id=fournisseur_id)
    if produits is not None:
        qs = qs.filter(pk__in=produits)
    v7 = ventes_par_produit(magasin_id, today - timedelta(days=6))
    v28 = ventes_par_produit(magasin_id, today - timedelta(days=27))
    encours = commandes_en_cours(magasin_id)
    sq = Stock.objects.all()
    if magasin_id:
        sq = sq.filter(magasin_id=magasin_id)
    stocks = {}
    for s in sq.values('produit_id', 'quantite', 'quantite_reservee'):
        stocks[s['produit_id']] = stocks.get(s['produit_id'], 0) + float(s['quantite'] - s['quantite_reservee'])
    out = []
    for p in qs:
        s7, s28 = v7.get(p.id, 0), v28.get(p.id, 0)
        anciens = max(s28 - s7, 0)
        demande = (s7 * 2 + anciens) / (7 * 2 + 21)
        tendance = (s7 / (s28 / 4)) if s28 > 0 else (1.0 if s7 == 0 else 2.0)
        demande *= min(max(tendance, 0.6), 1.6) ** 0.5  # ajustement modéré à la tendance
        stock = stocks.get(p.id, 0)
        delai = p.fournisseur_principal.delai_livraison_jours if p.fournisseur_principal else 3
        couverture = (stock / demande) if demande > 0 else None
        point_cmd = max(demande * (delai + JOURS_SECURITE), float(p.stock_min))
        objectif = demande * (delai + JOURS_COUVERTURE)
        if float(p.stock_max) > 0:
            objectif = min(max(objectif, float(p.stock_min)), float(p.stock_max))
        else:
            objectif = max(objectif, float(p.stock_min) * 2)
        en_cours = encours.get(p.id, 0)
        a_commander = max(objectif - stock - en_cours, 0) if stock + en_cours <= point_cmd else 0
        if not (p.unite and p.unite.decimale) and not p.vendu_au_poids:
            a_commander = float(int(a_commander + 0.999))
        rupture_le = (today + timedelta(days=int(couverture))) if couverture is not None else None
        if stock <= 0 and demande > 0:
            niveau = 'rupture'
        elif couverture is not None and couverture <= delai:
            niveau = 'critique'
        elif stock + en_cours <= point_cmd and (demande > 0 or stock < float(p.stock_min)):
            niveau = 'a_commander'
        elif demande == 0 and stock > 0 and s28 == 0:
            niveau = 'dormant'
        else:
            niveau = 'ok'
        out.append({
            'produit_id': p.id, 'code': p.code, 'designation': p.designation,
            'categorie': p.categorie.nom if p.categorie else None,
            'fournisseur_id': p.fournisseur_principal_id,
            'fournisseur': p.fournisseur_principal.raison_sociale if p.fournisseur_principal else None,
            'stock': round(stock, 3), 'stock_min': float(p.stock_min), 'stock_max': float(p.stock_max),
            'ventes_7j': s7, 'ventes_28j': s28, 'demande_jour': round(demande, 2),
            'tendance': round(tendance, 2), 'couverture_jours': round(couverture, 1) if couverture is not None else None,
            'rupture_estimee': rupture_le.isoformat() if rupture_le else None, 'delai_fournisseur': delai,
            'en_commande': en_cours, 'quantite_suggeree': round(a_commander, 3),
            'prix_achat': float(p.prix_achat), 'montant_estime': round(a_commander * float(p.prix_achat)),
            'niveau': niveau,
        })
    return out


ORDRE = {'rupture': 0, 'critique': 1, 'a_commander': 2, 'dormant': 3, 'ok': 4}


def suggestions_reappro(magasin_id=None, fournisseur_id=None):
    rows = [r for r in analyser(magasin_id, fournisseur_id) if r['quantite_suggeree'] > 0]
    rows.sort(key=lambda r: (ORDRE[r['niveau']], r['couverture_jours'] if r['couverture_jours'] is not None else 1e9))
    par_fournisseur = {}
    for r in rows:
        k = r['fournisseur_id'] or 0
        g = par_fournisseur.setdefault(k, {'fournisseur_id': r['fournisseur_id'],
                                           'fournisseur': r['fournisseur'] or 'Sans fournisseur', 'lignes': 0,
                                           'montant': 0})
        g['lignes'] += 1
        g['montant'] += r['montant_estime']
    return {'suggestions': rows, 'par_fournisseur': sorted(par_fournisseur.values(), key=lambda g: -g['montant']),
            'montant_total': sum(r['montant_estime'] for r in rows), 'genere_le': timezone.now().isoformat()}


def prevision_produit(produit_id, magasin_id=None, jours=14):
    """Historique 28 j + projection journalière (moyenne par jour de semaine × tendance)."""
    from apps.ventes.models import LigneVente
    today = timezone.localdate()
    debut = today - timedelta(days=55)
    qs = LigneVente.objects.filter(produit_id=produit_id, vente__statut='validee', vente__validated_at__date__gte=debut)
    if magasin_id:
        qs = qs.filter(vente__magasin_id=magasin_id)
    par_jour = {}
    for r in qs.values('vente__validated_at__date').annotate(q=Sum('quantite')):
        par_jour[r['vente__validated_at__date']] = float(r['q'])
    historique = [{'date': (debut + timedelta(days=i)).isoformat(), 'quantite': par_jour.get(debut + timedelta(days=i), 0)}
                  for i in range(56)]
    dow = {}
    for i in range(56):
        d = debut + timedelta(days=i)
        dow.setdefault(d.weekday(), []).append(par_jour.get(d, 0))
    moy_dow = {k: sum(v) / len(v) for k, v in dow.items()}
    a = analyser(magasin_id, produits=[produit_id])
    tendance = min(max(a[0]['tendance'], 0.6), 1.6) ** 0.5 if a else 1
    projection = [{'date': (today + timedelta(days=i)).isoformat(),
                   'quantite': round(moy_dow.get((today + timedelta(days=i)).weekday(), 0) * tendance, 2)}
                  for i in range(1, jours + 1)]
    return {'historique': historique[-28:], 'projection': projection, 'analyse': a[0] if a else None}
