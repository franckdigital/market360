"""Calculs d'indicateurs partagés (tableau de bord, BI, assistant)."""
from datetime import timedelta

from django.db.models import Count, F, Q, Sum
from django.db.models.functions import ExtractHour, ExtractWeekDay, TruncDate, TruncMonth
from django.utils import timezone
from django.utils.dateparse import parse_date

JOURS = ['Dimanche', 'Lundi', 'Mardi', 'Mercredi', 'Jeudi', 'Vendredi', 'Samedi']
MODES = {'especes': 'Espèces', 'orange_money': 'Orange Money', 'mtn_momo': 'MTN MoMo', 'moov_money': 'Moov Money',
         'wave': 'Wave', 'carte': 'Carte bancaire'}


def periode(request, defaut=29):
    q = request.query_params
    au = parse_date(q.get('au') or '') or timezone.localdate()
    du = parse_date(q.get('du') or '') or au - timedelta(days=defaut)
    if du > au:
        du, au = au, du
    return du, au


def magasin_scope(request):
    """Magasin effectif : celui de l'utilisateur, sauf droit multi-magasin (paramètre ?magasin optionnel)."""
    u = request.user
    m = request.query_params.get('magasin')
    if u.has_perm_code('multi_magasin'):
        return int(m) if m else None
    return u.magasin_id


def ventes_qs(du, au, magasin_id=None):
    from apps.ventes.models import Vente
    qs = Vente.objects.filter(statut='validee', validated_at__date__gte=du, validated_at__date__lte=au)
    if magasin_id:
        qs = qs.filter(magasin_id=magasin_id)
    return qs


def lignes_qs(du, au, magasin_id=None):
    from apps.ventes.models import LigneVente
    qs = LigneVente.objects.filter(vente__statut='validee', vente__validated_at__date__gte=du,
                                   vente__validated_at__date__lte=au)
    if magasin_id:
        qs = qs.filter(vente__magasin_id=magasin_id)
    return qs


def kpis(du, au, magasin_id=None):
    qs = ventes_qs(du, au, magasin_id)
    a = qs.aggregate(ca=Sum('total_ttc'), ht=Sum('total_ht'), cout=Sum('cout_total'), n=Count('id'),
                     remises=Sum('total_remise'), tva=Sum('total_tva'))
    ca, n = float(a['ca'] or 0), a['n'] or 0
    marge = float((a['ht'] or 0) - (a['cout'] or 0))
    from apps.ventes.models import Retour
    ret = Retour.objects.filter(created_at__date__gte=du, created_at__date__lte=au)
    if magasin_id:
        ret = ret.filter(vente__magasin_id=magasin_id)
    articles = float(lignes_qs(du, au, magasin_id).aggregate(q=Sum('quantite'))['q'] or 0)
    return {
        'chiffre_affaires': ca, 'chiffre_affaires_ht': float(a['ht'] or 0), 'tva': float(a['tva'] or 0),
        'tickets': n, 'panier_moyen': round(ca / n) if n else 0, 'marge_brute': round(marge),
        'taux_marge': round(marge / float(a['ht']) * 100, 1) if a['ht'] else 0,
        'remises': float(a['remises'] or 0), 'articles': articles,
        'articles_par_ticket': round(articles / n, 1) if n else 0,
        'retours': float(ret.aggregate(t=Sum('montant_rembourse'))['t'] or 0),
    }


def variation(actuel, precedent):
    if not precedent:
        return None
    return round((actuel - precedent) / precedent * 100, 1)


def comparaison(du, au, magasin_id=None):
    jours = (au - du).days + 1
    p_au = du - timedelta(days=1)
    p_du = p_au - timedelta(days=jours - 1)
    cur, prev = kpis(du, au, magasin_id), kpis(p_du, p_au, magasin_id)
    return cur, prev, {k: variation(cur[k], prev[k]) for k in cur}


def evolution(du, au, magasin_id=None, mensuel=False):
    qs = ventes_qs(du, au, magasin_id)
    trunc = TruncMonth if mensuel else TruncDate
    rows = {r['p']: r for r in qs.annotate(p=trunc('validated_at')).values('p')
            .annotate(ca=Sum('total_ttc'), n=Count('id'), ht=Sum('total_ht'), cout=Sum('cout_total'))}
    out = []
    if mensuel:
        for p, r in sorted(rows.items(), key=lambda x: x[0]):
            out.append({'date': p.strftime('%Y-%m'), 'ca': float(r['ca'] or 0), 'tickets': r['n'],
                        'marge': float((r['ht'] or 0) - (r['cout'] or 0))})
        return out
    d = du
    norm = {(k.date() if hasattr(k, 'date') else k): v for k, v in rows.items()}
    while d <= au:
        r = norm.get(d)
        out.append({'date': d.isoformat(), 'ca': float(r['ca'] or 0) if r else 0, 'tickets': r['n'] if r else 0,
                    'marge': float((r['ht'] or 0) - (r['cout'] or 0)) if r else 0})
        d += timedelta(days=1)
    return out


def repartition_paiements(du, au, magasin_id=None):
    from apps.ventes.models import Paiement
    qs = Paiement.objects.filter(statut='confirme', vente__statut='validee', vente__validated_at__date__gte=du,
                                 vente__validated_at__date__lte=au)
    if magasin_id:
        qs = qs.filter(vente__magasin_id=magasin_id)
    rows = list(qs.values('mode').annotate(montant=Sum('montant'), n=Count('id')).order_by('-montant'))
    total = sum(float(r['montant'] or 0) for r in rows) or 1
    return [{'mode': r['mode'], 'libelle': MODES.get(r['mode'], r['mode']), 'montant': float(r['montant'] or 0),
             'transactions': r['n'], 'part': round(float(r['montant'] or 0) / total * 100, 1)} for r in rows]


def ventes_horaires(du, au, magasin_id=None):
    rows = {r['h']: r for r in ventes_qs(du, au, magasin_id).annotate(h=ExtractHour('validated_at'))
            .values('h').annotate(ca=Sum('total_ttc'), n=Count('id'))}
    return [{'heure': f'{h:02d}h', 'ca': float(rows[h]['ca'] or 0) if h in rows else 0,
             'tickets': rows[h]['n'] if h in rows else 0} for h in range(6, 24)]


def ventes_jours_semaine(du, au, magasin_id=None):
    rows = {r['j']: r for r in ventes_qs(du, au, magasin_id).annotate(j=ExtractWeekDay('validated_at'))
            .values('j').annotate(ca=Sum('total_ttc'), n=Count('id'))}
    ordre = [2, 3, 4, 5, 6, 7, 1]
    return [{'jour': JOURS[j - 1][:3], 'ca': float(rows[j]['ca'] or 0) if j in rows else 0,
             'tickets': rows[j]['n'] if j in rows else 0} for j in ordre]


def top_produits(du, au, magasin_id=None, n=10, ordre='-ca', categorie=None):
    qs = lignes_qs(du, au, magasin_id)
    if categorie:
        qs = qs.filter(produit__categorie_id=categorie)
    rows = qs.values('produit', 'produit__code', 'designation').annotate(
        ca=Sum('montant_ttc'), ht=Sum('montant_ht'), qte=Sum('quantite'),
        cout=Sum(F('cout_unitaire') * F('quantite'))).order_by(ordre.replace('quantite', 'qte'))[:n]
    return [{'produit_id': r['produit'], 'code': r['produit__code'], 'designation': r['designation'],
             'ca': float(r['ca'] or 0), 'quantite': float(r['qte'] or 0),
             'marge': round(float((r['ht'] or 0) - (r['cout'] or 0))),
             'taux_marge': round(float((r['ht'] or 0) - (r['cout'] or 0)) / float(r['ht']) * 100, 1) if r['ht'] else 0}
            for r in rows]


def produits_sans_vente(du, au, magasin_id=None, n=20):
    from apps.catalogue.models import Produit
    from apps.stocks.models import Stock
    vendus = lignes_qs(du, au, magasin_id).values('produit')
    st = Stock.objects.filter(quantite__gt=0)
    if magasin_id:
        st = st.filter(magasin_id=magasin_id)
    qs = Produit.objects.filter(actif=True, pk__in=st.values('produit')).exclude(pk__in=vendus)[:n]
    return [{'produit_id': p.id, 'code': p.code, 'designation': p.designation} for p in qs]


def par_categorie(du, au, magasin_id=None):
    rows = lignes_qs(du, au, magasin_id).values('produit__categorie__nom', 'produit__categorie__couleur').annotate(
        ca=Sum('montant_ttc'), ht=Sum('montant_ht'), cout=Sum(F('cout_unitaire') * F('quantite'))).order_by('-ca')
    return [{'categorie': r['produit__categorie__nom'] or 'Sans catégorie', 'couleur': r['produit__categorie__couleur'],
             'ca': float(r['ca'] or 0), 'marge': round(float((r['ht'] or 0) - (r['cout'] or 0)))} for r in rows]


def par_magasin(du, au):
    rows = ventes_qs(du, au).values('magasin', 'magasin__nom').annotate(
        ca=Sum('total_ttc'), n=Count('id'), ht=Sum('total_ht'), cout=Sum('cout_total')).order_by('-ca')
    return [{'magasin_id': r['magasin'], 'magasin': r['magasin__nom'], 'ca': float(r['ca'] or 0), 'tickets': r['n'],
             'panier_moyen': round(float(r['ca'] or 0) / r['n']) if r['n'] else 0,
             'marge': round(float((r['ht'] or 0) - (r['cout'] or 0)))} for r in rows]


def par_caissier(du, au, magasin_id=None):
    rows = ventes_qs(du, au, magasin_id).filter(canal='caisse').values(
        'caissier', 'caissier__first_name', 'caissier__last_name').annotate(
        ca=Sum('total_ttc'), n=Count('id'), remises=Sum('total_remise')).order_by('-ca')
    return [{'caissier_id': r['caissier'], 'caissier': f"{r['caissier__first_name']} {r['caissier__last_name']}".strip(),
             'ca': float(r['ca'] or 0), 'tickets': r['n'], 'remises': float(r['remises'] or 0),
             'panier_moyen': round(float(r['ca'] or 0) / r['n']) if r['n'] else 0} for r in rows]


def par_canal(du, au, magasin_id=None):
    return [{'canal': r['canal'], 'ca': float(r['ca'] or 0), 'tickets': r['n']}
            for r in ventes_qs(du, au, magasin_id).values('canal').annotate(ca=Sum('total_ttc'), n=Count('id'))]


def clients_stats(du, au, magasin_id=None):
    qs = ventes_qs(du, au, magasin_id)
    identifies = qs.filter(client__isnull=False)
    n = qs.count()
    top = identifies.values('client', 'client__nom', 'client__prenoms').annotate(ca=Sum('total_ttc'), n=Count('id')) \
        .order_by('-ca')[:10]
    return {
        'taux_identification': round(identifies.count() / n * 100, 1) if n else 0,
        'ca_clients_fideles': float(identifies.aggregate(t=Sum('total_ttc'))['t'] or 0),
        'top_clients': [{'client_id': r['client'], 'nom': f"{r['client__prenoms'] or ''} {r['client__nom']}".strip(),
                         'ca': float(r['ca'] or 0), 'visites': r['n']} for r in top],
    }


def alertes_stock(magasin_id=None):
    from apps.stocks.models import Lot, Stock
    from apps.organisation.models import Parametres
    today = timezone.localdate()
    st = Stock.objects.filter(produit__actif=True)
    lots = Lot.objects.filter(statut='actif', quantite_restante__gt=0, date_peremption__isnull=False)
    if magasin_id:
        st = st.filter(magasin_id=magasin_id)
        lots = lots.filter(magasin_id=magasin_id)
    jours = Parametres.get().alerte_peremption_jours
    return {
        'ruptures': st.filter(quantite__lte=0).count(),
        'sous_seuil': st.filter(quantite__gt=0, quantite__lte=F('produit__stock_min')).count(),
        'negatifs': st.filter(quantite__lt=0).count(),
        'perimes': lots.filter(date_peremption__lt=today).count(),
        'bientot_perimes': lots.filter(date_peremption__gte=today,
                                       date_peremption__lte=today + timedelta(days=jours)).count(),
        'valeur_stock': float(st.filter(quantite__gt=0).aggregate(v=Sum(F('quantite') * F('produit__prix_achat')))['v']
                              or 0),
    }
