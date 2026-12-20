import hashlib
import hmac
import json
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action, api_view, permission_classes, authentication_classes
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from apps.core.fields import NomField

from apps.accounts.audit import log_action
from apps.accounts.services import authorize_supervisor
from apps.core.exceptions import BusinessError
from apps.core.mixins import BaseViewSet, ExportMixin, MagasinScopedMixin
from apps.core.models import next_reference
from apps.core.permissions import ModulePermission, user_can
from apps.core.utils import dec, money

from .models import LigneReleve, OperateurMobileMoney, ReleveOperateur, Reversement, TransactionMobileMoney
from .services import confirmer_transaction, echec_transaction, expirer_transactions, verifier_transaction


class OperateurSerializer(serializers.ModelSerializer):
    code_display = serializers.CharField(source='get_code_display', read_only=True)
    compte_nom = serializers.CharField(source='compte_tresorerie.nom', read_only=True, default=None)

    class Meta:
        model = OperateurMobileMoney
        fields = '__all__'


class TransactionSerializer(serializers.ModelSerializer):
    operateur_nom = serializers.CharField(source='operateur.nom', read_only=True)
    operateur_code = serializers.CharField(source='operateur.code', read_only=True)
    operateur_couleur = serializers.CharField(source='operateur.couleur', read_only=True)
    statut_display = serializers.CharField(source='get_statut_display', read_only=True)
    vente_numero = serializers.CharField(source='vente.numero', read_only=True, default=None)
    commande_reference = serializers.CharField(source='commande.reference', read_only=True, default=None)
    valide_par_nom = NomField(source='valide_par', default=None)
    caissier_nom = NomField(source='created_by', default=None)
    mode_confirmation_display = serializers.CharField(source='get_mode_confirmation_display', read_only=True)

    class Meta:
        model = TransactionMobileMoney
        exclude = ['payload_initiation', 'payload_confirmation']


class ReversementSerializer(serializers.ModelSerializer):
    operateur_nom = serializers.CharField(source='operateur.nom', read_only=True)
    compte_nom = serializers.CharField(source='compte_destination.nom', read_only=True, default=None)
    nb_transactions = serializers.IntegerField(source='transactions.count', read_only=True)

    class Meta:
        model = Reversement
        fields = '__all__'
        read_only_fields = ['reference', 'montant_net', 'created_by']


class ReleveSerializer(serializers.ModelSerializer):
    operateur_nom = serializers.CharField(source='operateur.nom', read_only=True)

    class Meta:
        model = ReleveOperateur
        fields = '__all__'
        read_only_fields = ['nb_lignes', 'nb_rapprochees', 'created_by']


class LigneReleveSerializer(serializers.ModelSerializer):
    transaction_reference = serializers.CharField(source='transaction.reference', read_only=True, default=None)
    montant_attendu = serializers.DecimalField(source='transaction.montant', max_digits=14, decimal_places=2,
                                               read_only=True, default=None)

    class Meta:
        model = LigneReleve
        fields = '__all__'


class OperateurViewSet(BaseViewSet):
    queryset = OperateurMobileMoney.objects.select_related('compte_tresorerie')
    serializer_class = OperateurSerializer
    audit_module = 'paiements'
    perm_read = None
    perm_write = 'paiements.configurer'
    pagination_class = None
    http_method_names = ['get', 'patch', 'put', 'head', 'options']


class TransactionViewSet(MagasinScopedMixin, ExportMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
                         viewsets.GenericViewSet):
    queryset = TransactionMobileMoney.objects.select_related('operateur', 'vente', 'commande', 'valide_par',
                                                             'created_by')
    serializer_class = TransactionSerializer
    permission_classes = [ModulePermission]
    audit_module = 'paiements'
    perm_read = ['paiements.voir', 'ventes.vendre']
    perm_actions = {'verifier': ['paiements.voir', 'ventes.vendre'], 'simuler': ['ventes.vendre', 'paiements.voir'],
                    'valider_manuellement': ['ventes.vendre', 'paiements.voir'], 'rembourser': 'paiements.rapprochement',
                    'statistiques': 'paiements.voir', 'echec_simule': ['ventes.vendre', 'paiements.voir']}
    filterset_fields = {'statut': ['exact', 'in'], 'operateur': ['exact'], 'operateur__code': ['exact'],
                        'mode_confirmation': ['exact'], 'created_at': ['date__gte', 'date__lte'],
                        'reversement': ['isnull', 'exact']}
    search_fields = ['reference', 'reference_operateur', 'telephone', 'vente__numero']
    export_fields = [('created_at', 'Date'), ('reference', 'Référence'), ('operateur.nom', 'Opérateur'),
                     ('montant', 'Montant'), ('frais', 'Frais'), ('telephone', 'Téléphone'), ('statut', 'Statut'),
                     ('reference_operateur', 'Réf. opérateur'), ('mode_confirmation', 'Confirmation'),
                     ('vente.numero', 'Ticket'), ('valide_par', 'Validé par')]
    export_title = 'Rapport Mobile Money'

    def list(self, request, *args, **kwargs):
        expirer_transactions()
        return super().list(request, *args, **kwargs)

    @action(detail=True, methods=['post'])
    def verifier(self, request, pk=None):
        return Response(TransactionSerializer(verifier_transaction(self.get_object())).data)

    @action(detail=True, methods=['post'])
    def simuler(self, request, pk=None):
        """Mode sandbox uniquement : simule la notification de confirmation de l'opérateur."""
        if settings.MARKET360['MOMO_MODE'] != 'sandbox':
            raise BusinessError('Simulation désactivée en production.', status_code=403)
        tx = self.get_object()
        tx = confirmer_transaction(tx, f'SBX{tx.operateur.code[:3].upper()}{timezone.now():%H%M%S}{tx.id}',
                                   'simulation', {'simulation': True}, user=request.user)
        return Response(TransactionSerializer(tx).data)

    @action(detail=True, methods=['post'])
    def echec_simule(self, request, pk=None):
        if settings.MARKET360['MOMO_MODE'] != 'sandbox':
            raise BusinessError('Simulation désactivée en production.', status_code=403)
        return Response(TransactionSerializer(echec_transaction(self.get_object(), 'echouee',
                                                                'Refus simulé (solde insuffisant)')).data)

    @action(detail=True, methods=['post'])
    def valider_manuellement(self, request, pk=None):
        """
        Procédure de validation manuelle strictement encadrée : responsable habilité (authentifié),
        référence opérateur unique (lue sur le relevé/SMS marchand, jamais sur le téléphone du client) et motif.
        """
        tx = self.get_object()
        motif = (request.data.get('motif') or '').strip()
        if len(motif) < 10:
            raise BusinessError('Motif détaillé obligatoire (10 caractères minimum).')
        validateur = request.user if request.user.has_perm_code('paiements.validation_manuelle') else \
            authorize_supervisor(request.data.get('superviseur'), 'paiements.validation_manuelle',
                                 f'validation manuelle {tx.reference}', tx)
        tx = confirmer_transaction(tx, request.data.get('reference_operateur'), 'manuelle',
                                   {'validation_manuelle': True}, user=validateur, motif=motif)
        return Response(TransactionSerializer(tx).data)

    @action(detail=True, methods=['post'])
    def rembourser(self, request, pk=None):
        tx = self.get_object()
        if tx.statut != 'a_rembourser':
            raise BusinessError('Transaction non concernée par un remboursement.')
        tx.statut = 'remboursee'
        tx.motif_validation = (request.data.get('reference') or '')[:255]
        tx.save(update_fields=['statut', 'motif_validation'])
        log_action('remboursement_momo', 'paiements', tx, niveau='warning')
        return Response(TransactionSerializer(tx).data)

    @action(detail=False)
    def statistiques(self, request):
        d1 = parse_date(request.query_params.get('du') or '') or timezone.localdate() - timedelta(days=29)
        d2 = parse_date(request.query_params.get('au') or '') or timezone.localdate()
        qs = self.get_queryset().filter(created_at__date__gte=d1, created_at__date__lte=d2)
        conf = qs.filter(statut='confirmee')
        par_op = list(conf.values('operateur__code', 'operateur__nom', 'operateur__couleur')
                      .annotate(montant=Sum('montant'), nb=Count('id'), frais=Sum('frais')).order_by('-montant'))
        par_jour = list(conf.values('created_at__date').annotate(montant=Sum('montant')).order_by('created_at__date'))
        return Response({
            'total_confirme': float(conf.aggregate(t=Sum('montant'))['t'] or 0),
            'nb_confirmees': conf.count(),
            'nb_en_attente': qs.filter(statut='en_attente').count(),
            'nb_echouees': qs.filter(statut__in=['echouee', 'expiree']).count(),
            'nb_manuelles': conf.filter(mode_confirmation='manuelle').count(),
            'a_rembourser': qs.filter(statut='a_rembourser').count(),
            'taux_succes': round(conf.count() / qs.exclude(statut='annulee').count() * 100, 1)
            if qs.exclude(statut='annulee').count() else 0,
            'par_operateur': [{'code': p['operateur__code'], 'nom': p['operateur__nom'],
                               'couleur': p['operateur__couleur'], 'montant': float(p['montant'] or 0),
                               'nb': p['nb'], 'frais': float(p['frais'] or 0)} for p in par_op],
            'par_jour': [{'date': p['created_at__date'].isoformat(), 'montant': float(p['montant'] or 0)}
                         for p in par_jour],
            'mode': settings.MARKET360['MOMO_MODE'],
        })


@api_view(['POST'])
@permission_classes([AllowAny])
@authentication_classes([])  # endpoint public : un jeton périmé ne doit jamais bloquer
def webhook(request, operateur):
    """
    Notification serveur-à-serveur de l'opérateur / agrégateur.
    Authentifiée par signature HMAC-SHA256 du corps (en-tête X-Signature) avec MOMO_WEBHOOK_SECRET.
    """
    secret = settings.MARKET360['MOMO_WEBHOOK_SECRET'].encode()
    signature = request.headers.get('X-Signature') or request.headers.get('Wave-Signature', '')
    attendu = hmac.new(secret, request.body, hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(signature.split('=')[-1], attendu):
        log_action('webhook_signature_invalide', 'paiements', details={'operateur': operateur}, niveau='critique')
        return Response({'detail': 'Signature invalide'}, status=401)
    try:
        payload = json.loads(request.body or b'{}')
    except ValueError:
        return Response({'detail': 'JSON invalide'}, status=400)
    ref = payload.get('reference') or payload.get('externalId') or payload.get('order_id') or \
        payload.get('client_reference')
    tx = TransactionMobileMoney.objects.filter(reference=ref, operateur__code=operateur).first()
    if not tx:
        return Response({'detail': 'Transaction inconnue'}, status=404)
    statut = str(payload.get('status') or payload.get('payment_status') or '').upper()
    try:
        if statut in ('SUCCESS', 'SUCCESSFUL', 'SUCCEEDED', 'CONFIRMED'):
            confirmer_transaction(tx, payload.get('transaction_id') or payload.get('financialTransactionId') or
                                  payload.get('txnid'), 'webhook', payload, montant_recu=payload.get('amount'))
        elif statut in ('FAILED', 'REJECTED', 'CANCELLED', 'EXPIRED'):
            echec_transaction(tx, 'echouee', f'Notification opérateur : {statut}')
    except BusinessError as e:
        return Response({'detail': e.message}, status=409)
    return Response({'ok': True})


class ReversementViewSet(BaseViewSet):
    queryset = Reversement.objects.select_related('operateur', 'compte_destination')
    serializer_class = ReversementSerializer
    audit_module = 'paiements'
    perm_read = ['paiements.voir', 'tresorerie.voir']
    perm_write = 'paiements.rapprochement'
    filterset_fields = ['operateur', 'statut']
    search_fields = ['reference', 'reference_operateur']
    http_method_names = ['get', 'post', 'head', 'options']
    export_fields = [('date', 'Date'), ('reference', 'Référence'), ('operateur.nom', 'Opérateur'),
                     ('montant_brut', 'Brut'), ('frais', 'Frais'), ('montant_net', 'Net'),
                     ('compte_destination.nom', 'Compte'), ('reference_operateur', 'Réf. opérateur')]
    export_title = 'Reversements Mobile Money'

    def perform_create(self, serializer):
        """Reversement des fonds électroniques vers la banque : mouvement de trésorerie distinct des ventes."""
        from apps.tresorerie.services import compte_par_defaut, transfert_fonds
        vd = serializer.validated_data
        brut, frais = money(vd['montant_brut']), money(vd.get('frais') or 0)
        if frais >= brut:
            raise BusinessError('Frais supérieurs au montant reversé.')
        with transaction.atomic():
            rev = serializer.save(reference=next_reference('REV', width=6), montant_net=brut - frais,
                                  created_by=self.request.user)
            ids = self.request.data.get('transactions') or []
            if ids:
                TransactionMobileMoney.objects.filter(pk__in=ids, operateur=rev.operateur, statut='confirmee',
                                                      reversement__isnull=True).update(reversement=rev)
            src = rev.operateur.compte_tresorerie or compte_par_defaut('mobile_money', operateur=rev.operateur.code)
            dst = rev.compte_destination or compte_par_defaut('banque')
            if src and dst:
                transfert_fonds(src, dst, brut, f'Reversement {rev.operateur.nom} {rev.reference}', self.request.user,
                                categorie='reversement_momo', frais=frais, date=rev.date, reference_source=rev.reference)
        from apps.comptabilite.services import ecriture_reversement, safe_ecriture
        safe_ecriture(ecriture_reversement, rev)
        log_action('reversement_momo', 'paiements', rev, details={'brut': str(brut), 'frais': str(frais)})


class ReleveViewSet(BaseViewSet):
    queryset = ReleveOperateur.objects.select_related('operateur')
    serializer_class = ReleveSerializer
    audit_module = 'paiements'
    perm_read = 'paiements.voir'
    perm_write = 'paiements.rapprochement'
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    http_method_names = ['get', 'post', 'delete', 'head', 'options']

    def perform_create(self, serializer):
        """Import d'un relevé opérateur (CSV/Excel : reference, date, montant, frais, telephone, type)."""
        from apps.catalogue.views import _read_rows
        rel = serializer.save(created_by=self.request.user)
        f = self.request.FILES.get('fichier')
        rows = _read_rows(f) if f else (self.request.data.get('lignes') or [])
        n = ok = 0
        for r in rows:
            ref = str(r.get('reference') or r.get('reference_operateur') or '').strip()
            if not ref:
                continue
            n += 1
            montant = money(str(r.get('montant') or 0).replace(' ', '').replace(',', '.'))
            tx = TransactionMobileMoney.objects.filter(Q(reference_operateur=ref) | Q(reference=ref),
                                                       operateur=rel.operateur).first()
            statut = 'non_trouvee'
            if tx:
                statut = 'rapprochee' if money(tx.montant) == montant else 'ecart_montant'
                # Une transaction en attente présente sur le relevé officiel est une confirmation fiable
                if tx.statut == 'en_attente' and statut == 'rapprochee':
                    try:
                        confirmer_transaction(tx, ref if not tx.reference_operateur else tx.reference_operateur,
                                              'releve', {'releve': rel.id})
                    except BusinessError:
                        pass
                ok += statut == 'rapprochee'
            d = r.get('date')
            LigneReleve.objects.create(
                releve=rel, reference_operateur=ref[:80], montant=montant,
                frais=money(str(r.get('frais') or 0).replace(',', '.')), telephone=str(r.get('telephone') or '')[:30],
                type=str(r.get('type') or 'paiement')[:20], statut=statut, transaction=tx,
                date=d if hasattr(d, 'year') else parse_datetime(str(d)) if d else None)
        rel.nb_lignes, rel.nb_rapprochees = n, ok
        rel.save(update_fields=['nb_lignes', 'nb_rapprochees'])
        log_action('import_releve', 'paiements', rel, details={'lignes': n, 'rapprochees': ok})

    @action(detail=True)
    def lignes(self, request, pk=None):
        rel = self.get_object()
        return Response(LigneReleveSerializer(rel.lignes.select_related('transaction'), many=True).data)


@api_view(['GET'])
def rapprochement(request):
    """
    État de rapprochement Mobile Money par opérateur :
    ventes encaissées ↔ transactions confirmées ↔ relevés opérateur ↔ reversements bancaires.
    """
    if not user_can(request.user, 'paiements.voir'):
        return Response({'detail': 'Droits insuffisants.'}, status=403)
    from apps.ventes.models import Paiement
    d1 = parse_date(request.query_params.get('du') or '') or timezone.localdate().replace(day=1)
    d2 = parse_date(request.query_params.get('au') or '') or timezone.localdate()
    resultat = []
    for op in OperateurMobileMoney.objects.all():
        txs = TransactionMobileMoney.objects.filter(operateur=op, created_at__date__gte=d1, created_at__date__lte=d2)
        conf = txs.filter(statut__in=['confirmee', 'a_rembourser', 'remboursee'])
        ventes = Paiement.objects.filter(mode=op.code, statut='confirme', vente__statut='validee',
                                         vente__validated_at__date__gte=d1, vente__validated_at__date__lte=d2)
        lignes_rel = LigneReleve.objects.filter(releve__operateur=op, transaction__in=conf)
        revs = Reversement.objects.filter(operateur=op, date__gte=d1, date__lte=d2).exclude(statut='annule')
        s = lambda q, f='montant': float(q.aggregate(t=Sum(f))['t'] or 0)  # noqa
        total_conf = s(conf)
        remb = s(txs.filter(statut='remboursee'))
        reverse_brut = s(revs, 'montant_brut')
        non_releve = conf.exclude(lignes_releve__isnull=False)
        resultat.append({
            'operateur': op.code, 'nom': op.nom, 'couleur': op.couleur,
            'ventes_encaissees': s(ventes), 'nb_ventes': ventes.count(),
            'transactions_confirmees': total_conf, 'nb_confirmees': conf.count(),
            'confirmees_releve': s(lignes_rel.filter(statut='rapprochee')),
            'frais_estimes': s(conf, 'frais'), 'remboursements': remb,
            'a_rembourser': s(txs.filter(statut='a_rembourser')),
            'reverse_brut': reverse_brut, 'frais_reversement': s(revs, 'frais'), 'reverse_net': s(revs, 'montant_net'),
            'solde_a_reverser': total_conf - remb - reverse_brut,
            'en_attente': txs.filter(statut='en_attente').count(),
            'rejetees': txs.filter(statut__in=['echouee', 'expiree']).count(),
            'validations_manuelles': conf.filter(mode_confirmation='manuelle').count(),
            'ecart_ventes_transactions': s(ventes) - float(conf.filter(vente__statut='validee').aggregate(
                t=Sum('montant'))['t'] or 0),
            'non_presentes_releve': TransactionSerializer(non_releve[:20], many=True).data if
            ReleveOperateur.objects.filter(operateur=op).exists() else [],
        })
    ecarts_releve = LigneReleveSerializer(LigneReleve.objects.filter(
        statut__in=['non_trouvee', 'ecart_montant']).select_related('transaction')[:50], many=True).data
    return Response({'du': d1.isoformat(), 'au': d2.isoformat(), 'operateurs': resultat,
                     'ecarts_releve': ecarts_releve})
