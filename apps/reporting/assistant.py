"""
Assistant intelligent en langage naturel (français), entièrement local.

Il comprend les questions courantes de gestion (« Quel est le chiffre d'affaires d'hier ? »,
« Quels produits risquent la rupture ? », « Top 5 des ventes ce mois », « Stock du riz parfumé »…),
respecte les droits de l'utilisateur et répond avec des données vérifiables + un lien vers l'écran détaillé.
"""
import re
import unicodedata
from datetime import date, timedelta

from django.db.models import Count, Q, Sum
from django.utils import timezone

from . import forecast
from . import services as S

MOIS = ['janvier', 'fevrier', 'mars', 'avril', 'mai', 'juin', 'juillet', 'aout', 'septembre', 'octobre',
        'novembre', 'decembre']

SUGGESTIONS = [
    "Quel est le chiffre d'affaires d'aujourd'hui ?",
    'Compare les ventes de cette semaine avec la semaine dernière',
    'Top 5 des produits les plus vendus ce mois',
    'Quels produits risquent la rupture ?',
    'Répartition des paiements Mobile Money cette semaine',
    'Quelle est la marge du mois dernier ?',
    'Performance des caissiers hier',
    'Produits périmés ou bientôt périmés',
    'Quel est le solde de trésorerie ?',
]


def norm(t):
    t = unicodedata.normalize('NFD', t.lower())
    t = ''.join(c for c in t if unicodedata.category(c) != 'Mn')
    return re.sub(r"[^a-z0-9%' ]", ' ', t).replace("'", ' ')


def fcfa(v):
    return f"{round(v):,}".replace(',', ' ') + ' FCFA'


def detecter_periode(q):
    today = timezone.localdate()
    m = re.search(r'(\d+) derniers? jours', q)
    if m:
        n = int(m.group(1))
        return today - timedelta(days=n - 1), today, f'les {n} derniers jours'
    if 'avant hier' in q:
        d = today - timedelta(days=2)
        return d, d, 'avant-hier'
    if 'hier' in q:
        d = today - timedelta(days=1)
        return d, d, 'hier'
    if 'semaine derniere' in q or 'semaine passee' in q:
        debut = today - timedelta(days=today.weekday() + 7)
        return debut, debut + timedelta(days=6), 'la semaine dernière'
    if 'semaine' in q:
        return today - timedelta(days=today.weekday()), today, 'cette semaine'
    if 'mois dernier' in q or 'mois passe' in q:
        fin = today.replace(day=1) - timedelta(days=1)
        return fin.replace(day=1), fin, 'le mois dernier'
    for i, mo in enumerate(MOIS):
        if re.search(rf'\b{mo}\b', q):
            an = today.year if i + 1 <= today.month else today.year - 1
            debut = date(an, i + 1, 1)
            fin = (date(an + (i + 1) // 12, (i + 1) % 12 + 1, 1) - timedelta(days=1))
            return debut, min(fin, today), f'{mo} {an}'
    if 'mois' in q:
        return today.replace(day=1), today, 'ce mois-ci'
    if 'annee derniere' in q:
        return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31), "l'année dernière"
    if 'annee' in q or ' an ' in f' {q} ':
        return date(today.year, 1, 1), today, 'cette année'
    return today, today, "aujourd'hui"


def detecter_nombre(q, defaut=5):
    m = re.search(r'\b(?:top|les|des)?\s*(\d{1,2})\b', q)
    return min(int(m.group(1)), 50) if m else defaut


def _resp(texte, intention, donnees=None, lien=None, graphique=None, tableau=None):
    return {'reponse': texte, 'intention': intention, 'donnees': donnees, 'lien': lien, 'graphique': graphique,
            'tableau': tableau, 'suggestions': SUGGESTIONS[:4]}


def _refus(perm_label):
    return _resp(f"Vous n'avez pas accès aux informations de {perm_label}. Rapprochez-vous de votre administrateur.",
                 'refus')


def repondre(question, request):
    u = request.user
    q = norm(question)
    mag = S.magasin_scope(request)
    du, au, lib = detecter_periode(q)
    can = u.has_perm_code
    voir_ventes = can('bi.voir') or can('ventes.voir_toutes')

    # ── Salutations / aide ──
    if re.fullmatch(r'\s*(bonjour|bonsoir|salut|hello|aide|help|\?)\s*', q):
        return _resp(f"Bonjour {u.first_name or u.username} ! Je peux vous renseigner sur les ventes, le stock, "
                     "les paiements, la trésorerie et les prévisions. Essayez une des suggestions ci-dessous.", 'aide')

    # ── Comparaison ──
    if re.search(r'compar|evolution|par rapport', q) and re.search(r'vente|ca\b|chiffre', q):
        if not voir_ventes:
            return _refus('ventes')
        cur, prev, var = S.comparaison(du, au, mag)
        v = var['chiffre_affaires']
        sens = 'en hausse' if (v or 0) > 0 else 'en baisse' if (v or 0) < 0 else 'stable'
        txt = (f"Sur {lib}, le chiffre d'affaires est de {fcfa(cur['chiffre_affaires'])} contre "
               f"{fcfa(prev['chiffre_affaires'])} sur la période précédente : {sens}"
               f"{f' de {abs(v)} %' if v is not None else ''}. Tickets : {cur['tickets']} "
               f"({'+' if (var['tickets'] or 0) >= 0 else ''}{var['tickets'] or 0} %), panier moyen "
               f"{fcfa(cur['panier_moyen'])}.")
        return _resp(txt, 'comparaison', {'actuel': cur, 'precedent': prev, 'variations': var}, '/reporting',
                     graphique={'type': 'bar', 'donnees': [
                         {'label': 'Période précédente', 'valeur': prev['chiffre_affaires']},
                         {'label': 'Période actuelle', 'valeur': cur['chiffre_affaires']}]})

    # ── Top / flop produits ──
    if re.search(r'top|meilleur|plus vendu|best|classement', q) and not re.search(r'client|caissier', q):
        if not voir_ventes:
            return _refus('ventes')
        n = detecter_nombre(q)
        rows = S.top_produits(du, au, mag, n, ordre='-quantite' if 'quantit' in q else '-ca')
        if not rows:
            return _resp(f'Aucune vente enregistrée pour {lib}.', 'top_produits')
        lignes = '\n'.join(f"{i + 1}. {r['designation']} — {fcfa(r['ca'])} ({r['quantite']:g} unités)"
                           for i, r in enumerate(rows))
        return _resp(f'Top {len(rows)} des produits ({lib}) :\n{lignes}', 'top_produits', rows, '/reporting',
                     tableau={'colonnes': ['Produit', 'CA', 'Quantité', 'Marge'],
                              'lignes': [[r['designation'], r['ca'], r['quantite'], r['marge']] for r in rows]})
    if re.search(r'moins vendu|flop|pire|ne se vend', q):
        if not voir_ventes:
            return _refus('ventes')
        rows = S.top_produits(du, au, mag, detecter_nombre(q), ordre='ca')
        dormants = S.produits_sans_vente(du, au, mag, 10)
        txt = f'Produits les moins vendus ({lib}) : ' + ', '.join(r['designation'] for r in rows[:5])
        if dormants:
            txt += f". {len(dormants)} produit(s) en stock n'ont réalisé aucune vente : " + \
                   ', '.join(d['designation'] for d in dormants[:5])
        return _resp(txt + '.', 'flop_produits', {'flop': rows, 'sans_vente': dormants}, '/reporting')

    # ── Clients ──
    if re.search(r'client', q) and re.search(r'top|meilleur|fidele|plus', q):
        if not (can('clients.voir') and voir_ventes):
            return _refus('clients')
        c = S.clients_stats(du, au, mag)
        if not c['top_clients']:
            return _resp(f'Aucun client identifié sur {lib}.', 'clients')
        lignes = '\n'.join(f"{i + 1}. {x['nom']} — {fcfa(x['ca'])} ({x['visites']} visites)"
                           for i, x in enumerate(c['top_clients'][:5]))
        return _resp(f"Meilleurs clients ({lib}) :\n{lignes}\nTaux d'identification des tickets : "
                     f"{c['taux_identification']} %.", 'clients', c, '/clients')

    # ── Caissiers ──
    if re.search(r'caissier|caissiere|vendeur|performance', q):
        if not (voir_ventes or can('rh.voir')):
            return _refus('performances')
        rows = S.par_caissier(du, au, mag)
        if not rows:
            return _resp(f'Aucune vente en caisse sur {lib}.', 'caissiers')
        lignes = '\n'.join(f"{i + 1}. {r['caissier']} — {fcfa(r['ca'])}, {r['tickets']} tickets, panier "
                           f"{fcfa(r['panier_moyen'])}" for i, r in enumerate(rows[:10]))
        return _resp(f'Performance des caissiers ({lib}) :\n{lignes}', 'caissiers', rows, '/rh/performances')

    # ── Paiements / Mobile Money ──
    if re.search(r'paiement|mobile money|momo|orange|mtn|moov|wave|espece|carte|moyen', q):
        if not (voir_ventes or can('paiements.voir')):
            return _refus('paiements')
        if re.search(r'attente|bloque|non confirm|echou', q):
            from apps.paiements.models import TransactionMobileMoney
            tx = TransactionMobileMoney.objects.filter(statut='en_attente')
            if mag:
                tx = tx.filter(magasin_id=mag)
            n = tx.count()
            return _resp(f"{n} transaction(s) Mobile Money en attente de confirmation pour "
                         f"{fcfa(float(tx.aggregate(t=Sum('montant'))['t'] or 0))}.", 'momo_attente', None,
                         '/mobile-money/transactions?statut=en_attente')
        rows = S.repartition_paiements(du, au, mag)
        if not rows:
            return _resp(f'Aucun encaissement sur {lib}.', 'paiements')
        lignes = '\n'.join(f"• {r['libelle']} : {fcfa(r['montant'])} ({r['part']} %, {r['transactions']} opérations)"
                           for r in rows)
        momo = sum(r['montant'] for r in rows if r['mode'] not in ('especes', 'carte'))
        return _resp(f'Répartition des encaissements ({lib}) :\n{lignes}\nTotal Mobile Money : {fcfa(momo)}.',
                     'paiements', rows, '/mobile-money',
                     graphique={'type': 'pie', 'donnees': [{'label': r['libelle'], 'valeur': r['montant']} for r in rows]})

    # ── Prévisions / rupture / réapprovisionnement ──
    if re.search(r'rupture|reappro|commander|prevision|risqu|manque|epuis', q):
        if not (can('stocks.voir') or can('achats.voir')):
            return _refus('stocks')
        rows = [r for r in forecast.analyser(mag) if r['niveau'] in ('rupture', 'critique', 'a_commander')]
        rows.sort(key=lambda r: (forecast.ORDRE[r['niveau']], r['couverture_jours'] or 0))
        if not rows:
            return _resp('Aucun risque de rupture détecté : les stocks couvrent la demande prévue. 👍', 'prevision')
        rupt = [r for r in rows if r['niveau'] == 'rupture']
        crit = [r for r in rows if r['niveau'] == 'critique']
        txt = (f"{len(rupt)} produit(s) en rupture, {len(crit)} en situation critique (couverture inférieure au délai "
               f"fournisseur) et {len(rows) - len(rupt) - len(crit)} à recommander.\n")
        txt += '\n'.join(f"• {r['designation']} : stock {r['stock']:g}, ~{r['demande_jour']:g}/jour"
                         f"{', rupture estimée le ' + r['rupture_estimee'] if r['rupture_estimee'] and r['stock'] > 0 else ''}"
                         f" → commander {r['quantite_suggeree']:g}" for r in rows[:8])
        return _resp(txt, 'prevision', rows[:50], '/stocks/previsions',
                     tableau={'colonnes': ['Produit', 'Stock', 'Demande/j', 'Couverture', 'À commander'],
                              'lignes': [[r['designation'], r['stock'], r['demande_jour'], r['couverture_jours'],
                                          r['quantite_suggeree']] for r in rows[:20]]})

    # ── Péremption ──
    if re.search(r'perim|peremption|expir|dlc|dluo', q):
        if not can('stocks.voir'):
            return _refus('stocks')
        from apps.stocks.models import Lot
        today = timezone.localdate()
        lots = Lot.objects.filter(statut='actif', quantite_restante__gt=0, date_peremption__isnull=False,
                                  date_peremption__lte=today + timedelta(days=30)).select_related('produit') \
            .order_by('date_peremption')
        if mag:
            lots = lots.filter(magasin_id=mag)
        if not lots:
            return _resp('Aucun lot périmé ou proche de la péremption (30 jours).', 'peremption')
        perimes = [l for l in lots if l.date_peremption < today]
        txt = f"{len(perimes)} lot(s) périmé(s) à retirer et {len(lots) - len(perimes)} à écouler sous 30 jours :\n"
        txt += '\n'.join(f"• {l.produit.designation} — lot {l.numero_lot or '—'}, {l.quantite_restante:g} u., "
                         f"{'PÉRIMÉ le' if l.date_peremption < today else 'expire le'} {l.date_peremption:%d/%m/%Y}"
                         for l in lots[:10])
        return _resp(txt, 'peremption', None, '/stocks/lots')

    # ── Stock d'un produit ──
    brut = re.sub(r"[?!.,;:]", ' ', question.lower()).replace('’', "'")
    m = re.search(r"(?:stock|reste|combien)\s+(?:de |du |des |d'|en |il reste |reste-t-il )*(.+)", brut)
    if m and can('stocks.voir') and not re.search(r'valeur|total|faible|bas|alerte|global', q):
        terme = m.group(1).strip()
        terme = re.sub(r"^(le|la|les|l'|un|une)\s*", '', terme)
        from apps.catalogue.models import Produit
        from apps.stocks.models import Stock
        mots = [w for w in terme.split() if len(w) > 2][:4]
        if mots:
            pq = Produit.objects.filter(actif=True)
            for w in mots:
                pq = pq.filter(Q(designation__icontains=w) | Q(code__iexact=w) | Q(codes_barres__code=w))
            prods = list(pq.distinct()[:8])
            if prods:
                lignes = []
                for p in prods:
                    st = Stock.objects.filter(produit=p)
                    if mag:
                        st = st.filter(magasin_id=mag)
                    qte = float(st.aggregate(q=Sum('quantite'))['q'] or 0)
                    etat = '🔴 rupture' if qte <= 0 else '🟠 sous le seuil' if qte <= float(p.stock_min) else '🟢'
                    lignes.append(f'• {p.designation} : {qte:g} {p.unite.code if p.unite else ""} {etat}')
                return _resp('Niveau de stock :\n' + '\n'.join(lignes), 'stock_produit', None,
                             f'/produits?search={mots[0]}')

    # ── Stock global ──
    if re.search(r'stock', q):
        if not can('stocks.voir'):
            return _refus('stocks')
        a = S.alertes_stock(mag)
        return _resp(f"Valeur du stock : {fcfa(a['valeur_stock'])}. {a['ruptures']} rupture(s), {a['sous_seuil']} "
                     f"produit(s) sous le seuil, {a['perimes']} lot(s) périmé(s), {a['bientot_perimes']} bientôt "
                     f"périmé(s).", 'stock', a, '/stocks')

    # ── Trésorerie ──
    if re.search(r'tresorerie|solde|banque|caisse centrale|liquidite', q):
        if not can('tresorerie.voir'):
            return _refus('trésorerie')
        from apps.tresorerie.models import CompteTresorerie
        comptes = list(CompteTresorerie.objects.filter(actif=True))
        total = sum(float(c.solde) for c in comptes)
        lignes = '\n'.join(f'• {c.nom} : {fcfa(float(c.solde))}' for c in comptes)
        return _resp(f'Solde global de trésorerie : {fcfa(total)}.\n{lignes}', 'tresorerie', None, '/tresorerie')

    # ── Dépenses ──
    if re.search(r'depense|charge', q):
        if not can('tresorerie.voir'):
            return _refus('trésorerie')
        from apps.tresorerie.models import Depense
        dq = Depense.objects.filter(date__gte=du, date__lte=au).exclude(statut='rejetee')
        rows = list(dq.values('categorie').annotate(t=Sum('montant')).order_by('-t'))
        total = sum(float(r['t']) for r in rows)
        lignes = '\n'.join(f"• {r['categorie']} : {fcfa(float(r['t']))}" for r in rows)
        return _resp(f'Dépenses ({lib}) : {fcfa(total)}.\n{lignes}', 'depenses', rows, '/tresorerie/depenses')

    # ── Marge ──
    if re.search(r'marge|benefice|rentab', q):
        if not voir_ventes:
            return _refus('ventes')
        k = S.kpis(du, au, mag)
        best = S.top_produits(du, au, mag, 3, ordre='-ht')
        return _resp(f"Marge brute {lib} : {fcfa(k['marge_brute'])} (taux de marge {k['taux_marge']} % du CA HT "
                     f"de {fcfa(k['chiffre_affaires_ht'])}). Produits les plus contributeurs : "
                     f"{', '.join(b['designation'] for b in best) or '—'}.", 'marge', k, '/reporting')

    # ── Panier moyen / tickets / CA (intention par défaut des questions de ventes) ──
    if re.search(r'panier', q) and voir_ventes:
        k = S.kpis(du, au, mag)
        return _resp(f"Panier moyen {lib} : {fcfa(k['panier_moyen'])} sur {k['tickets']} tickets "
                     f"({k['articles_par_ticket']} articles par ticket).", 'panier', k, '/reporting')
    if re.search(r'ticket|transaction|passage|frequentation', q) and voir_ventes:
        k = S.kpis(du, au, mag)
        return _resp(f"{k['tickets']} tickets {lib}, panier moyen {fcfa(k['panier_moyen'])}.", 'tickets', k,
                     '/ventes/historique')
    if re.search(r'heure|affluence|rush|pic', q) and voir_ventes:
        rows = S.ventes_horaires(du, au, mag)
        top = sorted(rows, key=lambda r: -r['tickets'])[:3]
        return _resp(f"Heures de plus forte affluence ({lib}) : " +
                     ', '.join(f"{r['heure']} ({r['tickets']} tickets)" for r in top if r['tickets']) + '.',
                     'affluence', rows, '/reporting',
                     graphique={'type': 'bar', 'donnees': [{'label': r['heure'], 'valeur': r['ca']} for r in rows]})
    if re.search(r'vente|chiffre|ca\b|recette|encaiss|vendu|combien', q):
        if not voir_ventes:
            if can('ventes.vendre'):
                from apps.ventes.models import Vente
                a = Vente.objects.filter(caissier=u, statut='validee', validated_at__date__gte=du,
                                         validated_at__date__lte=au).aggregate(t=Sum('total_ttc'), n=Count('id'))
                return _resp(f"Vos ventes {lib} : {fcfa(float(a['t'] or 0))} sur {a['n']} tickets.", 'mes_ventes')
            return _refus('ventes')
        k = S.kpis(du, au, mag)
        return _resp(f"Chiffre d'affaires {lib} : {fcfa(k['chiffre_affaires'])} TTC sur {k['tickets']} tickets "
                     f"(panier moyen {fcfa(k['panier_moyen'])}, marge brute {fcfa(k['marge_brute'])}).", 'ca', k,
                     '/reporting')

    return _resp("Je n'ai pas bien compris votre question. Je peux vous parler des ventes, de la marge, du stock, "
                 "des ruptures, des péremptions, des paiements Mobile Money, de la trésorerie et des caissiers.",
                 'inconnu')
