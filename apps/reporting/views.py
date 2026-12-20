import os
from datetime import timedelta

from django.conf import settings
from django.db.models import Count, F, Q, Sum
from django.http import HttpResponse
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.accounts.audit import log_action
from apps.core.exceptions import BusinessError
from apps.core.exports import build_pdf, build_xlsx
from apps.core.permissions import user_can

from . import forecast
from . import services as S
from .assistant import repondre


def _deny(request, *codes):
    if not any(user_can(request.user, c) for c in codes):
        return Response({'detail': 'Droits insuffisants.'}, status=403)
    return None


def _export(request, title, headers, rows):
    fmt = request.query_params.get('fmt')
    if fmt not in ('xlsx', 'pdf'):
        return None
    if fmt == 'pdf':
        resp = HttpResponse(build_pdf(title, headers, rows), content_type='application/pdf')
    else:
        resp = HttpResponse(build_xlsx(title, headers, rows),
                            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = f'attachment; filename="{title}.{fmt}"'
    log_action('export', 'reporting', details={'rapport': title, 'format': fmt})
    return resp


# ═══════════════════════════════ TABLEAU DE BORD ═══════════════════════════════
@api_view(['GET'])
def dashboard(request):
    """Tableau de bord d'accueil, adapté aux droits de l'utilisateur."""
    u = request.user
    mag = S.magasin_scope(request)
    today = timezone.localdate()
    data = {'date': today.isoformat(), 'magasin_id': mag}
    voir_ventes = u.has_perm_code('ventes.voir_toutes') or u.has_perm_code('bi.voir')
    if voir_ventes:
        jour = S.kpis(today, today, mag)
        hier = S.kpis(today - timedelta(days=1), today - timedelta(days=1), mag)
        debut_sem = today - timedelta(days=today.weekday())
        debut_mois = today.replace(day=1)
        semaine = S.kpis(debut_sem, today, mag)
        mois = S.kpis(debut_mois, today, mag)
        data['ventes'] = {
            'jour': jour, 'hier': hier, 'semaine': semaine, 'mois': mois,
            'variation_jour': {k: S.variation(jour[k], hier[k]) for k in ('chiffre_affaires', 'tickets', 'panier_moyen')},
            'evolution_30j': S.evolution(today - timedelta(days=29), today, mag),
            'horaires_jour': S.ventes_horaires(today, today, mag),
            'paiements_jour': S.repartition_paiements(today, today, mag),
            'paiements_mois': S.repartition_paiements(debut_mois, today, mag),
            'top_produits': S.top_produits(debut_mois, today, mag, 8),
            'categories': S.par_categorie(debut_mois, today, mag)[:8],
        }
    elif u.has_perm_code('ventes.vendre'):
        from apps.ventes.models import Vente
        mes = Vente.objects.filter(caissier=u, statut='validee', validated_at__date=today)
        a = mes.aggregate(ca=Sum('total_ttc'), n=Count('id'))
        data['mes_ventes'] = {'chiffre_affaires': float(a['ca'] or 0), 'tickets': a['n'] or 0,
                              'panier_moyen': round(float(a['ca'] or 0) / a['n']) if a['n'] else 0}
    if u.has_perm_code('stocks.voir'):
        data['stocks'] = S.alertes_stock(mag)
    if u.has_perm_code('paiements.voir'):
        from apps.paiements.models import TransactionMobileMoney
        tx = TransactionMobileMoney.objects.filter(created_at__date=today)
        if mag:
            tx = tx.filter(magasin_id=mag)
        data['mobile_money'] = {
            'confirmees': tx.filter(statut='confirmee').count(),
            'montant_confirme': float(tx.filter(statut='confirmee').aggregate(t=Sum('montant'))['t'] or 0),
            'en_attente': tx.filter(statut='en_attente').count(),
            'echouees': tx.filter(statut__in=['echouee', 'expiree']).count(),
            'par_operateur': [{'operateur': r['operateur__nom'], 'couleur': r['operateur__couleur'],
                               'montant': float(r['m'] or 0), 'n': r['n']}
                              for r in tx.filter(statut='confirmee').values('operateur__nom', 'operateur__couleur')
                              .annotate(m=Sum('montant'), n=Count('id'))],
        }
    if u.has_perm_code('caisse.valider_cloture') or u.has_perm_code('ventes.voir_toutes'):
        from apps.ventes.models import SessionCaisse
        ss = SessionCaisse.objects.all()
        if mag:
            ss = ss.filter(magasin_id=mag)
        data['caisses'] = {
            'ouvertes': ss.filter(statut='ouverte').count(),
            'a_valider': ss.filter(statut='fermee').count(),
            'ecarts_mois': float(ss.filter(fermeture_at__date__gte=today.replace(day=1))
                                 .aggregate(e=Sum('ecart_especes'))['e'] or 0),
            'sessions': [{'id': s.id, 'reference': s.reference, 'caisse': s.caisse.nom, 'caissier': str(s.caissier),
                          'statut': s.statut, 'ouverture_at': s.ouverture_at}
                         for s in ss.filter(statut__in=['ouverte', 'fermee']).select_related('caisse', 'caissier')[:10]],
        }
    if u.has_perm_code('tresorerie.voir'):
        from apps.tresorerie.models import CompteTresorerie
        comptes = CompteTresorerie.objects.filter(actif=True)
        data['tresorerie'] = {'solde_total': float(sum(c.solde for c in comptes)),
                              'par_type': {t: float(sum(c.solde for c in comptes if c.type == t))
                                           for t in ('caisse', 'banque', 'mobile_money')}}
    if u.has_perm_code('ecommerce.voir'):
        from apps.ecommerce.models import CommandeClient
        cq = CommandeClient.objects.all()
        if mag:
            cq = cq.filter(magasin_id=mag)
        data['ecommerce'] = {'a_traiter': cq.filter(statut__in=['nouvelle', 'confirmee']).count(),
                             'en_cours': cq.filter(statut__in=['en_preparation', 'prete', 'en_livraison']).count()}
    if u.has_perm_code('clients.voir'):
        from apps.clients.models import Client
        data['clients'] = {'total': Client.objects.filter(actif=True).count(),
                           'nouveaux_mois': Client.objects.filter(created_at__date__gte=today.replace(day=1)).count()}
    return Response(data)


# ═══════════════════════════════ BI ═══════════════════════════════
@api_view(['GET'])
def bi(request):
    if (r := _deny(request, 'bi.voir')):
        return r
    du, au = S.periode(request)
    mag = S.magasin_scope(request)
    cur, prev, var = S.comparaison(du, au, mag)
    mensuel = (au - du).days > 120
    return Response({
        'du': du.isoformat(), 'au': au.isoformat(), 'kpis': cur, 'precedent': prev, 'variations': var,
        'evolution': S.evolution(du, au, mag, mensuel),
        'paiements': S.repartition_paiements(du, au, mag),
        'horaires': S.ventes_horaires(du, au, mag),
        'jours_semaine': S.ventes_jours_semaine(du, au, mag),
        'categories': S.par_categorie(du, au, mag),
        'top_produits': S.top_produits(du, au, mag, 10),
        'flop_produits': S.top_produits(du, au, mag, 10, ordre='ca'),
        'forte_marge': S.top_produits(du, au, mag, 10, ordre='-ht'),
        'sans_vente': S.produits_sans_vente(du, au, mag),
        'magasins': S.par_magasin(du, au) if request.user.has_perm_code('multi_magasin') else [],
        'caissiers': S.par_caissier(du, au, mag),
        'canaux': S.par_canal(du, au, mag),
        'clients': S.clients_stats(du, au, mag),
    })


@api_view(['GET'])
def rapport_ventes_produits(request):
    if (r := _deny(request, 'bi.voir', 'ventes.voir_toutes')):
        return r
    du, au = S.periode(request)
    mag = S.magasin_scope(request)
    rows = S.top_produits(du, au, mag, n=5000, categorie=request.query_params.get('categorie'))
    exp = _export(request, f'Ventes par produit {du} au {au}',
                  ['Code', 'Désignation', 'Quantité', 'CA TTC', 'Marge', 'Taux marge %'],
                  [[x['code'], x['designation'], x['quantite'], x['ca'], x['marge'], x['taux_marge']] for x in rows])
    return exp or Response({'du': du, 'au': au, 'lignes': rows})


@api_view(['GET'])
def rapport_journalier(request):
    """Synthèse journalière / périodique : ventes, paiements, caissiers, catégories (PDF & Excel)."""
    if (r := _deny(request, 'bi.voir', 'ventes.voir_toutes')):
        return r
    du, au = S.periode(request, defaut=0)
    mag = S.magasin_scope(request)
    k = S.kpis(du, au, mag)
    pay = S.repartition_paiements(du, au, mag)
    cais = S.par_caissier(du, au, mag)
    if request.query_params.get('fmt') in ('xlsx', 'pdf'):
        rows = [['Chiffre d\'affaires TTC', k['chiffre_affaires']], ['Tickets', k['tickets']],
                ['Panier moyen', k['panier_moyen']], ['Marge brute', k['marge_brute']], ['Remises', k['remises']],
                ['Retours', k['retours']], ['', '']]
        rows += [[f"Paiement — {p['libelle']}", p['montant']] for p in pay]
        rows += [['', '']] + [[f"Caissier — {c['caissier']}", c['ca']] for c in cais]
        return _export(request, f'Rapport des ventes {du} au {au}', ['Indicateur', 'Valeur'], rows)
    return Response({'du': du, 'au': au, 'kpis': k, 'paiements': pay, 'caissiers': cais,
                     'categories': S.par_categorie(du, au, mag)})


# ═══════════════════════════════ PRÉVISIONS ═══════════════════════════════
@api_view(['GET'])
def previsions(request):
    if (r := _deny(request, 'stocks.voir', 'achats.voir', 'bi.voir')):
        return r
    mag = S.magasin_scope(request)
    rows = forecast.analyser(mag, request.query_params.get('fournisseur'))
    niveau = request.query_params.get('niveau')
    if niveau:
        rows = [x for x in rows if x['niveau'] == niveau]
    rows.sort(key=lambda x: (forecast.ORDRE[x['niveau']],
                             x['couverture_jours'] if x['couverture_jours'] is not None else 1e9))
    resume = {k: 0 for k in forecast.ORDRE}
    for x in forecast.analyser(mag):
        resume[x['niveau']] += 1
    exp = _export(request, 'Prévisions de stock', ['Code', 'Produit', 'Stock', 'Demande/j', 'Couverture (j)',
                                                     'Rupture estimée', 'À commander', 'Niveau'],
                  [[x['code'], x['designation'], x['stock'], x['demande_jour'], x['couverture_jours'],
                    x['rupture_estimee'], x['quantite_suggeree'], x['niveau']] for x in rows])
    return exp or Response({'resume': resume, 'produits': rows[:500]})


@api_view(['GET'])
def prevision_produit(request, produit_id):
    if (r := _deny(request, 'stocks.voir', 'achats.voir', 'bi.voir')):
        return r
    return Response(forecast.prevision_produit(produit_id, S.magasin_scope(request)))


@api_view(['GET'])
def suggestions_reappro(request):
    if (r := _deny(request, 'achats.voir', 'achats.gerer', 'stocks.voir')):
        return r
    return Response(forecast.suggestions_reappro(S.magasin_scope(request), request.query_params.get('fournisseur')))


# ═══════════════════════════════ ANOMALIES ═══════════════════════════════
@api_view(['GET'])
def anomalies(request):
    """Détection d'anomalies : fraude potentielle, erreurs de caisse, incohérences."""
    if (r := _deny(request, 'audit.voir', 'bi.voir', 'caisse.valider_cloture')):
        return r
    from apps.accounts.models import LoginHistory
    from apps.organisation.models import Parametres
    from apps.paiements.models import TransactionMobileMoney
    from apps.ventes.models import LigneVente, SessionCaisse, Vente
    du, au = S.periode(request, defaut=6)
    mag = S.magasin_scope(request)
    par = Parametres.get()
    out = []

    def add(type_, gravite, titre, detail, lien=None, valeur=None):
        out.append({'type': type_, 'gravite': gravite, 'titre': titre, 'detail': detail, 'lien': lien,
                    'valeur': valeur})

    v = Vente.objects.filter(created_at__date__gte=du, created_at__date__lte=au)
    if mag:
        v = v.filter(magasin_id=mag)
    for r in v.filter(validated_at__isnull=False).values('caissier__first_name', 'caissier__last_name').annotate(
            ann=Count('id', filter=Q(statut='annulee')), tot=Count('id')):
        if r['tot'] >= 10 and r['ann'] / r['tot'] > 0.05:
            add('annulations', 'haute', 'Taux d\'annulation anormal',
                f"{r['caissier__first_name']} {r['caissier__last_name']} : {r['ann']} annulations sur {r['tot']} "
                f"ventes ({r['ann'] / r['tot'] * 100:.1f} %)", '/ventes/historique?statut=annulee')
    ss = SessionCaisse.objects.filter(fermeture_at__date__gte=du, fermeture_at__date__lte=au).select_related(
        'caissier', 'caisse')
    if mag:
        ss = ss.filter(magasin_id=mag)
    for s in ss:
        if s.ecart_especes is not None and abs(s.ecart_especes) > par.tolerance_ecart_caisse:
            add('ecart_caisse', 'haute' if s.ecart_especes < 0 else 'moyenne', 'Écart de caisse',
                f'{s.reference} ({s.caisse.nom}, {s.caissier}) : écart de {s.ecart_especes:.0f} FCFA',
                f'/caisse/clotures/{s.id}', float(s.ecart_especes))
    for x in v.filter(statut='validee', total_brut__gt=0).annotate(
            pct=F('total_remise') * 100 / F('total_brut')).filter(pct__gt=20).select_related('caissier')[:20]:
        add('remise', 'moyenne', 'Remise élevée', f'Ticket {x.numero} : {x.total_remise:.0f} FCFA de remise '
            f'({x.caissier})', f'/ventes/historique?search={x.numero}')
    for x in v.filter(nb_impressions__gt=2)[:20]:
        add('reimpression', 'basse', 'Réimpressions multiples', f'Ticket {x.numero} imprimé {x.nb_impressions} fois',
            f'/ventes/historique?search={x.numero}')
    lv = LigneVente.objects.filter(vente__in=v.filter(statut='validee'), cout_unitaire__gt=0,
                                   montant_ht__lt=F('cout_unitaire') * F('quantite')).select_related('vente')
    for l in lv[:20]:
        add('vente_a_perte', 'moyenne', 'Vente à perte', f'{l.designation} vendu sous le prix de revient '
            f'(ticket {l.vente.numero})', f'/produits?search={l.designation}')
    tx = TransactionMobileMoney.objects.filter(created_at__date__gte=du, created_at__date__lte=au)
    if mag:
        tx = tx.filter(magasin_id=mag)
    for t in tx.filter(mode_confirmation='manuelle').select_related('operateur'):
        add('momo_manuel', 'moyenne', 'Validation Mobile Money manuelle',
            f'{t.operateur.nom} {t.montant:.0f} FCFA — réf. {t.reference_operateur}', '/mobile-money/transactions')
    for t in tx.filter(statut='en_attente', created_at__lt=timezone.now() - timedelta(minutes=30))[:20]:
        add('momo_bloque', 'moyenne', 'Transaction Mobile Money bloquée',
            f'{t.reference} en attente depuis plus de 30 min', '/mobile-money/transactions')
    for r in LoginHistory.objects.filter(succes=False, created_at__date__gte=du).values('identifiant').annotate(
            n=Count('id')).filter(n__gte=5):
        add('connexion', 'haute', 'Tentatives de connexion échouées',
            f"{r['n']} échecs pour l'identifiant « {r['identifiant']} »", '/securite/connexions')
    from apps.stocks.models import Stock
    neg = Stock.objects.filter(quantite__lt=0)
    if mag:
        neg = neg.filter(magasin_id=mag)
    if neg.exists():
        add('stock_negatif', 'moyenne', 'Stocks négatifs', f'{neg.count()} produit(s) en stock négatif : '
            'réceptions non saisies ou erreurs de scan', '/stocks?etat=negatif')
    ordre = {'haute': 0, 'moyenne': 1, 'basse': 2}
    out.sort(key=lambda a: ordre[a['gravite']])
    return Response({'du': du, 'au': au, 'total': len(out), 'anomalies': out})


# ═══════════════════════════════ NOTIFICATIONS ═══════════════════════════════
@api_view(['GET'])
def notifications(request):
    """Alertes contextuelles pour la cloche du header (selon les droits)."""
    u = request.user
    mag = None if u.has_perm_code('multi_magasin') else u.magasin_id
    f = {'magasin_id': mag} if mag else {}
    items = []

    def add(id_, titre, message, type_, lien, n):
        if n:
            items.append({'id': id_, 'titre': titre, 'message': message, 'type': type_, 'lien': lien, 'count': n})

    if u.has_perm_code('stocks.voir'):
        a = S.alertes_stock(mag)
        add('ruptures', 'Ruptures de stock', f"{a['ruptures']} produit(s) en rupture", 'danger', '/stocks?etat=rupture',
            a['ruptures'])
        add('sous_seuil', 'Stock bas', f"{a['sous_seuil']} produit(s) sous le seuil minimum", 'warning',
            '/stocks?etat=alerte', a['sous_seuil'])
        add('perimes', 'Produits périmés', f"{a['perimes']} lot(s) périmé(s) à retirer", 'danger',
            '/stocks/lots?peremption=perime', a['perimes'])
        add('peremption', 'Péremption proche', f"{a['bientot_perimes']} lot(s) bientôt périmé(s)", 'warning',
            '/stocks/lots?peremption=proche', a['bientot_perimes'])
    if u.has_perm_code('caisse.valider_cloture'):
        from apps.ventes.models import SessionCaisse
        n = SessionCaisse.objects.filter(statut='fermee', **f).count()
        add('clotures', 'Clôtures à valider', f'{n} session(s) de caisse en attente de validation', 'info',
            '/caisse/clotures', n)
    if u.has_perm_code('paiements.voir'):
        from apps.paiements.models import TransactionMobileMoney
        n = TransactionMobileMoney.objects.filter(statut='en_attente', **f,
                                                  created_at__lt=timezone.now() - timedelta(minutes=10)).count()
        add('momo', 'Mobile Money en attente', f'{n} transaction(s) non confirmée(s) depuis plus de 10 min', 'warning',
            '/mobile-money/transactions?statut=en_attente', n)
        n = TransactionMobileMoney.objects.filter(statut='a_rembourser', **f).count()
        add('momo_remb', 'Remboursements Mobile Money', f'{n} remboursement(s) à traiter', 'warning',
            '/mobile-money/transactions?statut=a_rembourser', n)
    if u.has_perm_code('achats.valider'):
        from apps.achats.models import BonCommande
        n = BonCommande.objects.filter(statut='a_valider', **f).count()
        add('bc', 'Commandes à valider', f'{n} bon(s) de commande en attente de validation', 'info',
            '/achats/commandes?statut=a_valider', n)
    if u.has_perm_code('depenses.valider'):
        from apps.tresorerie.models import Depense
        n = Depense.objects.filter(statut='brouillon').count()
        add('depenses', 'Dépenses à valider', f'{n} dépense(s) en attente', 'info', '/tresorerie/depenses', n)
    if u.has_perm_code('pertes.valider'):
        from apps.logistique.models import Perte
        n = Perte.objects.filter(statut='declaree', **f).count()
        add('pertes', 'Pertes à valider', f'{n} déclaration(s) de perte', 'warning', '/logistique/pertes', n)
    if u.has_perm_code('ecommerce.gerer'):
        from apps.ecommerce.models import CommandeClient
        n = CommandeClient.objects.filter(statut__in=['nouvelle', 'confirmee'], **f).count()
        add('cmd', 'Commandes en ligne', f'{n} commande(s) à préparer', 'success', '/ecommerce', n)
    if u.has_perm_code('rh.gerer'):
        from apps.rh.models import Conge
        n = Conge.objects.filter(statut='demande').count()
        add('conges', 'Demandes de congé', f'{n} demande(s) à traiter', 'info', '/rh/conges', n)
    if u.must_change_password:
        add('pwd', 'Sécurité', 'Changez votre mot de passe provisoire', 'danger', '/profil', 1)
    # Événements adressés personnellement (annulations de vente, reprises de caisse…) : temps réel par la cloche
    from apps.accounts.models import Notification
    evts = Notification.objects.filter(user=u)
    non_lues = evts.filter(lue_at__isnull=True).count()
    evenements = [{'id': n.pk, 'titre': n.titre, 'message': n.message, 'niveau': n.niveau, 'categorie': n.categorie,
                   'lien': n.lien, 'lue': n.lue_at is not None, 'created_at': n.created_at} for n in evts[:30]]
    return Response({'total': sum(i['count'] for i in items) + non_lues, 'items': items,
                     'evenements': evenements, 'non_lues': non_lues})


@api_view(['POST'])
def notifications_lire(request):
    """Marque des notifications comme lues : {ids: [...]} ou toutes si ids est absent."""
    from apps.accounts.models import Notification
    qs = Notification.objects.filter(user=request.user, lue_at__isnull=True)
    ids = request.data.get('ids')
    if ids:
        qs = qs.filter(pk__in=ids)
    n = qs.update(lue_at=timezone.now())
    return Response({'lues': n})


# ═══════════════════════════════ ASSISTANT ═══════════════════════════════
@api_view(['POST'])
def assistant(request):
    if (r := _deny(request, 'assistant.utiliser')):
        return r
    question = (request.data.get('question') or '').strip()
    if not question:
        raise BusinessError('Posez une question.')
    rep = repondre(question, request)
    log_action('assistant', 'reporting', details={'question': question[:200], 'intention': rep.get('intention')})
    return Response(rep)


# ═══════════════════════════════ SAUVEGARDES ═══════════════════════════════
@api_view(['GET', 'POST'])
def sauvegardes(request):
    if (r := _deny(request, 'securite.gerer')):
        return r
    d = settings.MARKET360['BACKUP_DIR']
    if request.method == 'POST':
        from django.core.management import call_command
        from io import StringIO
        out = StringIO()
        try:
            call_command('sauvegarde', stdout=out)
        except Exception as exc:  # noqa
            log_action('sauvegarde_echec', 'securite', details={'erreur': str(exc)[:300]}, niveau='critique')
            raise BusinessError(f'Échec de la sauvegarde : {exc}')
        log_action('sauvegarde', 'securite', details={'sortie': out.getvalue()[-300:]})
    fichiers = []
    if os.path.isdir(d):
        for name in sorted(os.listdir(d), reverse=True):
            p = os.path.join(d, name)
            if os.path.isfile(p):
                st = os.stat(p)
                fichiers.append({'nom': name, 'taille': st.st_size,
                                 'date': timezone.datetime.fromtimestamp(st.st_mtime, tz=timezone.get_current_timezone())})
    return Response({'dossier': d, 'externe': settings.MARKET360['BACKUP_EXTERNAL_DIR'] or None,
                     'fichiers': fichiers[:50]})
