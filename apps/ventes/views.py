from django.db.models import Q
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action, api_view
from rest_framework.response import Response

from apps.accounts.audit import log_action
from apps.catalogue.services import find_by_code
from apps.core.exceptions import BusinessError
from apps.core.exports import build_document_pdf, pdf_response
from apps.core.mixins import ExportMixin, MagasinScopedMixin
from apps.core.permissions import ModulePermission, user_can

from . import services
from .models import Retour, ScanEvent, ScanSession, SessionCaisse, Vente
from .serializers import RetourSerializer, SessionCaisseSerializer, VenteListSerializer, VenteSerializer


class SessionCaisseViewSet(MagasinScopedMixin, ExportMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
                           viewsets.GenericViewSet):
    queryset = SessionCaisse.objects.select_related('caisse', 'magasin', 'caissier', 'cloture_validee_par')
    serializer_class = SessionCaisseSerializer
    permission_classes = [ModulePermission]
    audit_module = 'ventes'
    perm_read = ['ventes.voir', 'caisse.ouvrir', 'caisse.valider_cloture']
    perm_actions = {'ouvrir': 'caisse.ouvrir', 'courante': ['caisse.ouvrir', 'ventes.vendre'],
                    'fermer': ['caisse.ouvrir', 'caisse.valider_cloture'], 'valider_cloture': 'caisse.valider_cloture',
                    'rapport': ['caisse.ouvrir', 'ventes.voir', 'caisse.valider_cloture'],
                    'pdf': ['caisse.ouvrir', 'ventes.voir', 'caisse.valider_cloture'],
                    'relais': ['caisse.ouvrir', 'caisse.valider_cloture'], 'reprendre': 'caisse.ouvrir',
                    'prendre_relais': 'caisse.ouvrir', 'solde_veille': ['caisse.ouvrir', 'ventes.vendre'],
                    'journal': ['caisse.ouvrir', 'ventes.voir', 'caisse.valider_cloture', 'audit.voir']}
    filterset_fields = {'statut': ['exact'], 'caisse': ['exact'], 'caissier': ['exact'], 'magasin': ['exact'],
                        'ouverture_at': ['date__gte', 'date__lte', 'date']}
    search_fields = ['reference', 'caissier__first_name', 'caissier__last_name']
    export_fields = [('reference', 'Session'), ('caisse.nom', 'Caisse'), ('caissier', 'Caissier'),
                     ('ouverture_at', 'Ouverture'), ('fermeture_at', 'Fermeture'), ('statut', 'Statut'),
                     ('fond_initial', 'Fond'), ('especes_theoriques', 'Espèces théoriques'),
                     ('especes_comptees', 'Espèces comptées'), ('ecart_especes', 'Écart')]
    export_title = 'Sessions de caisse'

    def list(self, request, *args, **kwargs):
        services.fermer_sessions_expirees()
        return super().list(request, *args, **kwargs)

    def get_queryset(self):
        qs = super().get_queryset()
        u = self.request.user
        if not (u.has_perm_code('ventes.voir_toutes') or u.has_perm_code('caisse.valider_cloture')):
            qs = qs.filter(caissier=u)
        return qs

    @action(detail=False, methods=['post'])
    def ouvrir(self, request):
        from apps.organisation.models import Caisse
        caisse = Caisse.objects.filter(pk=request.data.get('caisse')).first()
        if not caisse:
            raise BusinessError('Sélectionnez une caisse.')
        if not request.user.has_perm_code('multi_magasin') and request.user.magasin_id and \
                caisse.magasin_id != request.user.magasin_id:
            raise BusinessError("Cette caisse n'appartient pas à votre magasin.", status_code=403)
        s = services.ouvrir_session(caisse, request.user, request.data.get('fond_initial'))
        return Response(SessionCaisseSerializer(s).data, status=201)

    @action(detail=False)
    def courante(self, request):
        services.fermer_sessions_expirees()
        s = SessionCaisse.objects.select_related('caisse', 'magasin').filter(caissier=request.user,
                                                                             statut='ouverte').first()
        return Response(SessionCaisseSerializer(s).data if s else None)

    @action(detail=False)
    def solde_veille(self, request):
        """Solde de la veille (dernière journée travaillée) du caissier connecté + horaires de la journée de caisse."""
        from apps.organisation.models import Parametres
        services.fermer_sessions_expirees()
        par = Parametres.get()
        return Response({'solde': services.solde_veille(request.user),
                         'heure_ouverture': par.heure_ouverture_caisse.strftime('%H:%M'),
                         'heure_fermeture_auto': par.heure_fermeture_auto.strftime('%H:%M'),
                         'fond_ouverture_zero': par.fond_ouverture_zero,
                         'ouverture_possible': timezone.localtime().time() >= par.heure_ouverture_caisse})

    @action(detail=True)
    def rapport(self, request, pk=None):
        s = self.get_object()
        return Response(s.rapport if s.statut != 'ouverte' and s.rapport else services.rapport_session(s))

    @action(detail=True, methods=['post'])
    def fermer(self, request, pk=None):
        s = services.fermer_session(self.get_object(), request.user, request.data.get('especes_comptees') or 0,
                                    request.data.get('billetage'), request.data.get('observations', ''),
                                    request.data.get('justification_ecart', ''))
        return Response(SessionCaisseSerializer(s).data)

    @action(detail=True, methods=['post'])
    def relais(self, request, pk=None):
        """Relève : la caisse passe à une collègue présente (qui confirme avec son PIN ou mot de passe)."""
        s = services.passer_relais(self.get_object(), request.user, request.data.get('entrant'),
                                   request.data.get('especes_comptees') or 0, request.data.get('billetage'),
                                   request.data.get('observations', ''))
        return Response(SessionCaisseSerializer(s).data, status=201)

    @action(detail=False, methods=['post'])
    def prendre_relais(self, request):
        """Relève demandée par la caissière qui arrive ; la caissière en poste (ou un responsable) confirme."""
        from apps.organisation.models import Caisse
        caisse = Caisse.objects.filter(pk=request.data.get('caisse')).first()
        if not caisse:
            raise BusinessError('Sélectionnez une caisse.')
        s = services.prendre_relais(caisse, request.user, request.data.get('sortante'),
                                    request.data.get('especes_comptees') or 0, request.data.get('billetage'),
                                    request.data.get('observations', ''))
        return Response(SessionCaisseSerializer(s).data, status=201)

    @action(detail=False, methods=['post'])
    def reprendre(self, request):
        """Reprise d'une caisse dont la caissière est indisponible (autorisation responsable + motif)."""
        from apps.organisation.models import Caisse
        caisse = Caisse.objects.filter(pk=request.data.get('caisse')).first()
        if not caisse:
            raise BusinessError('Sélectionnez une caisse.')
        if not request.user.has_perm_code('multi_magasin') and request.user.magasin_id and \
                caisse.magasin_id != request.user.magasin_id:
            raise BusinessError("Cette caisse n'appartient pas à votre magasin.", status_code=403)
        s = services.reprendre_caisse(caisse, request.user, request.data.get('superviseur'),
                                      request.data.get('especes_comptees') or 0, request.data.get('billetage'),
                                      (request.data.get('motif') or '').strip())
        return Response(SessionCaisseSerializer(s).data, status=201)

    @action(detail=True)
    def journal(self, request, pk=None):
        """Traçabilité de la session : ouverture, relève/reprise, ventes annulées, autorisations, fermeture."""
        from django.db.models import Q
        from apps.accounts.models import AuditLog
        from apps.accounts.serializers import AuditLogSerializer
        s = self.get_object()
        ids_sessions = [str(x) for x in filter(None, [s.pk, s.session_precedente_id,
                                                       getattr(getattr(s, 'session_suivante', None), 'pk', None)])]
        ids_ventes = [str(v) for v in s.ventes.values_list('pk', flat=True)]
        logs = AuditLog.objects.select_related('user').filter(
            Q(objet_type='SessionCaisse', objet_id__in=ids_sessions) | Q(objet_type='Vente', objet_id__in=ids_ventes)
        ).order_by('-created_at')[:300]
        return Response(AuditLogSerializer(logs, many=True).data)

    @action(detail=True, methods=['post'])
    def valider_cloture(self, request, pk=None):
        s = services.valider_cloture(self.get_object(), request.user, request.data.get('observations', ''),
                                     request.data.get('especes_comptees'), request.data.get('billetage'))
        return Response(SessionCaisseSerializer(s).data)

    @action(detail=True)
    def pdf(self, request, pk=None):
        s = self.get_object()
        r = s.rapport if s.statut != 'ouverte' and s.rapport else services.rapport_session(s)
        rows = [[m['libelle'], m['encaisse'], m['rembourse'], m['net']] for m in r['par_mode'] if m['encaisse'] or m['rembourse']]
        totaux = [('Ventes brutes', r['ventes_brutes']), ('Remboursements', r['remboursements']),
                  ('Ventes nettes', r['ventes_nettes']), ('Espèces théoriques', r['especes_theoriques'])]
        if r.get('especes_comptees') is not None:
            totaux += [('Espèces comptées', r['especes_comptees']), ('Écart de caisse', r['ecart_especes'])]
        totaux.append(('TOTAL ENCAISSÉ NET', r['total_encaisse_net']))
        content = build_document_pdf(
            'RAPPORT DE CLÔTURE', s.reference,
            [('Caisse', s.caisse.nom), ('Magasin', s.magasin.nom), ('Caissier', s.caissier),
             ('Statut', s.get_statut_display()),
             ('Ouverture', timezone.localtime(s.ouverture_at).strftime('%d/%m/%Y %H:%M')),
             ('Fermeture', timezone.localtime(s.fermeture_at).strftime('%d/%m/%Y %H:%M') if s.fermeture_at else '—'),
             ('Nombre de ventes', r['nb_ventes']), ('Annulations', f"{r['nb_annulations']} ({r['montant_annulations']:.0f})"),
             ('Fond initial', f"{r['fond_initial']:.0f}"), ('Validée par', s.cloture_validee_par)],
            ['Moyen de paiement', 'Encaissé', 'Remboursé', 'Net'], rows, totaux,
            ("Les montants Mobile Money ne sont pas des espèces présentes dans le tiroir-caisse : ils sont détenus "
             "par les opérateurs jusqu'au reversement. " + (s.observations or '')))
        return pdf_response(content, f'cloture-{s.reference}.pdf')


class VenteViewSet(MagasinScopedMixin, ExportMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
                   viewsets.GenericViewSet):
    queryset = Vente.objects.select_related('caissier', 'client', 'caisse', 'magasin', 'session') \
        .prefetch_related('lignes', 'paiements__transaction')
    permission_classes = [ModulePermission]
    audit_module = 'ventes'
    perm_read = ['ventes.voir', 'ventes.vendre']
    perm_actions = {'checkout': 'ventes.vendre', 'calculer': 'ventes.vendre', 'statut_paiement': 'ventes.vendre',
                    'mettre_en_attente': 'ventes.vendre', 'reprendre': 'ventes.vendre', 'abandonner': 'ventes.vendre',
                    'annuler': ['ventes.vendre', 'ventes.annuler'], 'annulation_info': ['ventes.vendre', 'ventes.annuler'], 'retour': ['ventes.vendre', 'ventes.rembourser'],
                    'ticket': ['ventes.voir', 'ventes.vendre'], 'reimprimer': ['ventes.voir', 'ventes.vendre'],
                    'synchroniser': 'ventes.vendre', 'en_attente': 'ventes.vendre'}
    filterset_fields = {'statut': ['exact', 'in'], 'caisse': ['exact'], 'caissier': ['exact'], 'client': ['exact'],
                        'session': ['exact'], 'magasin': ['exact'], 'canal': ['exact'], 'hors_ligne': ['exact'],
                        'created_at': ['date__gte', 'date__lte', 'date']}
    search_fields = ['numero', 'client__nom', 'client__telephone']
    ordering_fields = ['created_at', 'total_ttc']
    export_fields = [('numero', 'Ticket'), ('created_at', 'Date'), ('magasin.nom', 'Magasin'), ('caisse.nom', 'Caisse'),
                     ('caissier', 'Caissier'), ('client', 'Client'), ('total_ttc', 'Montant TTC'),
                     ('total_remise', 'Remises'), ('statut', 'Statut')]
    export_title = 'Ventes'

    def get_serializer_class(self):
        return VenteListSerializer if self.action == 'list' else VenteSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        u = self.request.user
        if not u.has_perm_code('ventes.voir_toutes'):
            qs = qs.filter(caissier=u)
        if self.action == 'list' and not self.request.query_params.get('statut') and \
                not self.request.query_params.get('statut__in'):
            qs = qs.exclude(statut='en_attente')
        return qs

    @action(detail=False, methods=['post'])
    def calculer(self, request):
        """Aperçu serveur du panier (promotions, taxes, fidélité) sans enregistrement."""
        from apps.clients.models import Client
        session = SessionCaisse.objects.filter(pk=request.data.get('session')).first()
        mag = session.magasin_id if session else request.user.magasin_id
        client = Client.objects.filter(pk=request.data.get('client')).first() if request.data.get('client') else None
        p = services.calculer_panier(request.data.get('lignes') or [], mag, client,
                                     request.data.get('remise_globale') or 0, int(request.data.get('points_utilises') or 0))
        return Response({
            'lignes': [{'produit': l['produit'].id, 'designation': l['produit'].designation,
                        'quantite': float(l['quantite']), 'prix_unitaire': float(l['prix_unitaire']),
                        'brut': float(l['brut']), 'remise_promo': float(l['remise']),
                        'libelle_promotion': l['libelle_promotion'], 'remise_manuelle': float(l['remise_manuelle']),
                        'remise_fidelite': float(l['remise_fidelite']), 'total': float(l['ttc']),
                        'taux_tva': float(l['taux_tva'])} for l in p['lignes']],
            'total_brut': float(p['total_brut']), 'total_promotions': float(p['total_promotions']),
            'total_remise_manuelle': float(p['total_remise_manuelle']), 'remise_fidelite': float(p['remise_fidelite']),
            'total_ht': float(p['total_ht']), 'total_tva': float(p['total_tva']), 'total_ttc': float(p['total_ttc']),
        })

    @action(detail=False, methods=['post'])
    def checkout(self, request):
        vente, doublon = services.checkout(request.data, request.user)
        if not doublon:
            log_action('vente', 'ventes', vente, details={'montant': str(vente.total_ttc), 'statut': vente.statut})
        return Response({**VenteSerializer(vente).data, 'doublon': doublon},
                        status=status.HTTP_200_OK if doublon else status.HTTP_201_CREATED)

    @action(detail=True)
    def statut_paiement(self, request, pk=None):
        """Suivi en temps réel des paiements Mobile Money d'une vente (interrogé par la caisse)."""
        from apps.paiements.services import verifier_transaction
        vente = self.get_object()
        for p in vente.paiements.select_related('transaction__operateur'):
            if p.transaction and p.transaction.statut == 'en_attente':
                verifier_transaction(p.transaction)
        vente = Vente.objects.get(pk=vente.pk)
        return Response(VenteSerializer(vente).data)

    @action(detail=True, methods=['post'])
    def abandonner(self, request, pk=None):
        v = services.abandonner_vente(self.get_object(), request.user, request.data.get('motif', ''))
        return Response(VenteSerializer(v).data)

    @action(detail=True)
    def annulation_info(self, request, pk=None):
        """Indique à l'écran quelle autorisation demander avant d'annuler (droit, petit montant ou responsable)."""
        v = self.get_object()
        from apps.organisation.models import Parametres
        p = Parametres.get()
        return Response({'mode': services.mode_annulation(v, request.user), 'montant': float(v.total_ttc),
                         'seuil_montant': p.annulation_libre_montant, 'seuil_delai': p.annulation_libre_delai})

    @action(detail=True, methods=['post'])
    def annuler(self, request, pk=None):
        v = services.annuler_vente(self.get_object(), request.user, (request.data.get('motif') or '').strip(),
                                   request.data.get('superviseur'))
        return Response(VenteSerializer(v).data)

    @action(detail=True, methods=['post'])
    def retour(self, request, pk=None):
        r = services.retour_marchandises(self.get_object(), request.user, request.data.get('lignes') or [],
                                         request.data.get('mode') or 'especes', (request.data.get('motif') or '').strip(),
                                         request.data.get('superviseur'), request.data.get('session'))
        return Response(RetourSerializer(r).data, status=201)

    @action(detail=False, methods=['post'])
    def mettre_en_attente(self, request):
        """Met un panier de côté (client qui revient plus tard) — sans paiement ni impact stock."""
        from apps.core.models import next_reference
        session = SessionCaisse.objects.filter(pk=request.data.get('session'), caissier=request.user,
                                               statut='ouverte').first()
        if not session:
            raise BusinessError('Session de caisse ouverte requise.')
        p = services.calculer_panier(request.data.get('lignes') or [], session.magasin_id)
        from .models import LigneVente
        v = Vente.objects.create(numero=next_reference('ATT', daily=True), session=session, caisse=session.caisse,
                                 magasin=session.magasin, caissier=request.user, statut='en_attente',
                                 total_brut=p['total_brut'], total_ht=p['total_ht'], total_tva=p['total_tva'],
                                 total_ttc=p['total_ttc'], note=(request.data.get('note') or '')[:255],
                                 client_id=request.data.get('client') or None, created_at=timezone.now())
        LigneVente.objects.bulk_create([LigneVente(
            vente=v, produit=l['produit'], designation=l['produit'].designation, quantite=l['quantite'],
            prix_unitaire=l['prix_unitaire'], remise=l['remise'], taux_tva=l['taux_tva'], montant_ht=l['ht'],
            montant_tva=l['tva'], montant_ttc=l['ttc'], code_barre=l['code_barre'][:64]) for l in p['lignes']])
        return Response(VenteListSerializer(v).data, status=201)

    @action(detail=False)
    def en_attente(self, request):
        qs = Vente.objects.filter(statut='en_attente', caissier=request.user).prefetch_related('lignes', 'paiements')
        return Response(VenteListSerializer(qs, many=True).data)

    @action(detail=True, methods=['post'])
    def reprendre(self, request, pk=None):
        v = self.get_object()
        if v.statut != 'en_attente':
            raise BusinessError("Ce panier n'est pas en attente.")
        data = {'client': v.client_id, 'note': v.note,
                'lignes': [{'produit': l.produit_id, 'quantite': float(l.quantite), 'designation': l.designation,
                            'prix_unitaire': float(l.prix_unitaire), 'code_barre': l.code_barre}
                           for l in v.lignes.all()]}
        v.delete()
        return Response(data)

    @action(detail=True)
    def ticket(self, request, pk=None):
        from apps.organisation.models import Parametres
        v = self.get_object()
        p = Parametres.get()
        return Response({'vente': VenteSerializer(v).data, 'enseigne': {
            'nom': p.nom_enseigne, 'slogan': p.slogan, 'adresse': v.magasin.adresse or p.adresse,
            'telephone': v.magasin.telephone or p.telephone, 'ncc': p.ncc, 'rccm': p.rccm,
            'entete': p.ticket_entete, 'pied': p.ticket_pied, 'devise': p.symbole_devise, 'magasin': v.magasin.nom}})

    @action(detail=True, methods=['post'])
    def reimprimer(self, request, pk=None):
        v = self.get_object()
        v.nb_impressions += 1
        v.save(update_fields=['nb_impressions'])
        if v.nb_impressions > 1:
            log_action('reimpression_ticket', 'ventes', v, niveau='warning', details={'n': v.nb_impressions})
        return Response({'nb_impressions': v.nb_impressions})

    @action(detail=False, methods=['post'])
    def synchroniser(self, request):
        """Synchronisation des ventes réalisées hors connexion (idempotente grâce à client_uuid)."""
        resultats = []
        for data in request.data.get('ventes') or []:
            uid = data.get('client_uuid')
            try:
                data['hors_ligne'] = True
                vente, doublon = services.checkout(data, request.user)
                resultats.append({'client_uuid': uid, 'statut': 'doublon' if doublon else 'synchronisee',
                                  'numero': vente.numero, 'id': vente.id})
                if not doublon:
                    log_action('synchronisation_vente', 'ventes', vente, details={'hors_ligne': True})
            except BusinessError as e:
                resultats.append({'client_uuid': uid, 'statut': 'conflit', 'erreur': e.message})
                log_action('conflit_synchronisation', 'ventes', niveau='warning',
                           details={'client_uuid': uid, 'erreur': e.message})
        return Response({'resultats': resultats,
                         'synchronisees': sum(1 for r in resultats if r['statut'] == 'synchronisee'),
                         'conflits': sum(1 for r in resultats if r['statut'] == 'conflit')})


class RetourViewSet(MagasinScopedMixin, ExportMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
                    viewsets.GenericViewSet):
    queryset = Retour.objects.select_related('vente', 'effectue_par', 'autorise_par')
    serializer_class = RetourSerializer
    permission_classes = [ModulePermission]
    audit_module = 'ventes'
    magasin_field = 'vente__magasin'
    perm_read = ['ventes.voir', 'ventes.rembourser']
    filterset_fields = {'mode_remboursement': ['exact'], 'session': ['exact'], 'created_at': ['date__gte', 'date__lte']}
    search_fields = ['reference', 'vente__numero', 'motif']
    export_fields = [('reference', 'Référence'), ('vente.numero', 'Ticket'), ('created_at', 'Date'),
                     ('motif', 'Motif'), ('mode_remboursement', 'Mode'), ('montant_rembourse', 'Montant'),
                     ('effectue_par', 'Effectué par'), ('autorise_par', 'Autorisé par')]
    export_title = 'Retours et remboursements'


# ─── Scanner mobile appairé (le téléphone devient le lecteur de la caisse) ────
TELEPHONE_TIMEOUT = 45  # secondes sans signal avant de considérer le téléphone déconnecté


def _scan_session_data(s):
    connecte = bool(s.telephone_connecte_at) and \
        (timezone.now() - s.telephone_connecte_at).total_seconds() < TELEPHONE_TIMEOUT
    session = s.caisse.sessions.filter(statut='ouverte').first() if s.caisse_id else None
    return {'id': s.id, 'code': s.code, 'contexte': s.contexte, 'caisse': s.caisse.nom if s.caisse else None,
            'caisse_id': s.caisse_id, 'magasin': s.caisse.magasin.nom if s.caisse_id else None,
            'session_caisse': session.reference if session else None,
            'user': str(s.user), 'expires_at': s.expires_at, 'telephone_connecte': connecte,
            'dernier_scan_at': s.dernier_scan_at}


@api_view(['POST'])
def scan_session_create(request):
    if not user_can(request.user, 'ventes.vendre'):
        return Response({'detail': 'Droits insuffisants.'}, status=403)
    from apps.organisation.models import Caisse
    caisse = Caisse.objects.filter(pk=request.data.get('caisse')).first()
    s = services.creer_scan_session(request.user, caisse, request.data.get('contexte', 'caisse'))
    # « after » : la caisse ne rejoue pas les scans déjà reçus (appairage réutilisé)
    return Response({**_scan_session_data(s), 'after': s.events.order_by('-id').values_list('id', flat=True).first() or 0},
                    status=201)


@api_view(['POST'])
def scan_session_join(request):
    caisse_id = request.data.get('caisse')
    autorisation = request.data.get('autorisation')
    if caisse_id:
        # QR code fixe collé sur la caisse : on retrouve l'appairage actif du poste
        qs = ScanSession.objects.filter(caisse_id=caisse_id, contexte='caisse', actif=True,
                                        expires_at__gt=timezone.now()).select_related('user', 'caisse')
        s = qs.filter(user=request.user).order_by('-created_at').first() or qs.order_by('-created_at').first()
        if not s:
            return Response({'detail': "Cette caisse n'est pas ouverte : ouvrez la session sur le poste de caisse, "
                                       "puis scannez de nouveau ce QR code."}, status=404)
    else:
        s = services.scan_session_active(request.data.get('code'))
    if not s:
        return Response({'detail': "Code d'appairage invalide ou expiré."}, status=404)
    if not _peut_scanner(s, request.user):
        if not autorisation:
            # Caisse tenue par une collègue : le téléphone propose d'aider, de prendre le relais ou de reprendre
            return Response({'detail': f'{s.caisse.nom if s.caisse else "Cette caisse"} est tenue par {s.user}.',
                             'code': 'caisse_tenue', 'caisse_id': s.caisse_id,
                             'caisse': s.caisse.nom if s.caisse else None, 'caissier': str(s.user),
                             'caissier_login': s.user.username}, status=403)
        from apps.accounts.services import verify_credentials
        qui = verify_credentials(autorisation, f'scanner pour {s.caisse.nom if s.caisse else s.code}', s)
        if qui.id != s.user_id and not qui.has_perm_code('ventes.autoriser'):
            return Response({'detail': f'Seule {s.user} (caissière en poste) ou un responsable peut vous autoriser.'},
                            status=403)
        s.invites = sorted(set(s.invites or []) | {request.user.id})
        s.save(update_fields=['invites'])
        log_action('appairage_scanner_tiers', 'ventes', s.caisse, niveau='warning', details={
            'caisse': s.caisse.nom if s.caisse else '', 'caissier': str(s.user), 'aide': str(request.user),
            'autorise_par': str(qui)})
    s.telephone_connecte_at = timezone.now()
    s.save(update_fields=['telephone_connecte_at'])
    log_action('appairage_scanner', 'ventes', details={'code': s.code})
    return Response(_scan_session_data(s))


@api_view(['POST'])
def scan_session_push(request, code):
    s = services.scan_session_active(code)
    if not s:
        return Response({'detail': 'Appairage expiré : rescannez le QR de la caisse.'}, status=404)
    if not _peut_scanner(s, request.user):
        return Response({'detail': 'Non autorisé.'}, status=403)
    barcode = (request.data.get('code_barre') or '').strip()
    produit, q = find_by_code(barcode)
    ev = ScanEvent.objects.create(session=s, code_barre=barcode[:64], produit=produit,
                                  quantite=request.data.get('quantite') or 1)
    s.dernier_scan_at = s.telephone_connecte_at = timezone.now()
    s.save(update_fields=['dernier_scan_at', 'telephone_connecte_at'])
    return Response({'id': ev.id, 'reconnu': bool(produit),
                     'produit': {'id': produit.id, 'designation': produit.designation,
                                 'prix_vente': float(produit.prix_vente)} if produit else None})


@api_view(['GET'])
def scan_session_events(request, pk):
    s = ScanSession.objects.filter(pk=pk, user=request.user).first()
    if not s:
        return Response({'detail': 'Session introuvable.'}, status=404)
    after = int(request.query_params.get('after') or 0)
    events = s.events.filter(id__gt=after).select_related('produit')[:50]
    return Response({'session': _scan_session_data(s), 'events': [
        {'id': e.id, 'code_barre': e.code_barre, 'quantite': float(e.quantite), 'produit_id': e.produit_id,
         'created_at': e.created_at} for e in events]})


@api_view(['GET'])
def scan_session_actives(request):
    """Caisses du caissier prêtes à recevoir les scans du téléphone (liaison sans QR code)."""
    qs = ScanSession.objects.filter(user=request.user, actif=True, contexte='caisse', expires_at__gt=timezone.now()) \
        .select_related('caisse__magasin').order_by('-created_at')
    return Response([_scan_session_data(s) for s in qs if s.caisse_id])


def _peut_scanner(s, user):
    return s.user_id == user.id or user.id in (s.invites or []) or user_can(user, 'ventes.autoriser')


def _session_telephone(request, code):
    s = services.scan_session_active(code)
    if not s:
        return None, Response({'detail': 'Appairage expiré : reliez de nouveau le téléphone à la caisse.'}, status=404)
    if not _peut_scanner(s, request.user):
        return None, Response({'detail': 'Non autorisé.'}, status=403)
    return s, None


@api_view(['POST'])
def scan_session_ping(request, code):
    """Signal de vie du téléphone (toutes les ~15 s) : la caisse affiche « téléphone connecté »."""
    s, err = _session_telephone(request, code)
    if err:
        return err
    s.telephone_connecte_at = timezone.now()
    s.save(update_fields=['telephone_connecte_at'])
    return Response(_scan_session_data(s))


@api_view(['POST'])
def scan_session_quitter(request, code):
    """Le téléphone se détache de la caisse (la caisse reste appairable)."""
    s, err = _session_telephone(request, code)
    if err:
        return err
    s.telephone_connecte_at = None
    s.save(update_fields=['telephone_connecte_at'])
    return Response(status=204)


@api_view(['POST'])
def scan_session_close(request, pk):
    ScanSession.objects.filter(pk=pk, user=request.user).update(actif=False)
    return Response(status=204)
