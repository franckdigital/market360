from datetime import timedelta

from django.db.models import Count, Q, Sum
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import serializers
from rest_framework.decorators import action, api_view
from rest_framework.response import Response
from apps.core.fields import NomField

from apps.accounts.audit import log_action
from apps.core.exceptions import BusinessError
from apps.core.mixins import BaseViewSet, ScopedViewSet
from apps.core.permissions import user_can

from .models import Conge, Employe, Planning, Presence, Prime


class EmployeSerializer(serializers.ModelSerializer):
    magasin_nom = serializers.CharField(source='magasin.nom', read_only=True, default=None)
    nom_complet = serializers.CharField(source='__str__', read_only=True)
    type_contrat_display = serializers.CharField(source='get_type_contrat_display', read_only=True)
    username = serializers.CharField(source='user.username', read_only=True, default=None)
    matricule = serializers.CharField(required=False, allow_blank=True)

    class Meta:
        model = Employe
        fields = '__all__'
        read_only_fields = ['created_by']

    def create(self, validated):
        if not validated.get('matricule'):
            from apps.core.models import next_reference
            validated['matricule'] = next_reference('EMP', width=4)
        return super().create(validated)


class PlanningSerializer(serializers.ModelSerializer):
    employe_nom = NomField(source='employe')
    caisse_nom = serializers.CharField(source='caisse.nom', read_only=True, default=None)

    class Meta:
        model = Planning
        fields = '__all__'

    def validate(self, data):
        if data.get('heure_fin') and data.get('heure_debut') and data['heure_fin'] <= data['heure_debut']:
            raise serializers.ValidationError("L'heure de fin doit suivre l'heure de début.")
        return data


class PresenceSerializer(serializers.ModelSerializer):
    employe_nom = NomField(source='employe')
    statut_display = serializers.CharField(source='get_statut_display', read_only=True)

    class Meta:
        model = Presence
        fields = '__all__'


class CongeSerializer(serializers.ModelSerializer):
    employe_nom = NomField(source='employe')
    type_display = serializers.CharField(source='get_type_display', read_only=True)
    nb_jours = serializers.IntegerField(read_only=True)
    approuve_par_nom = NomField(source='approuve_par', default=None)

    class Meta:
        model = Conge
        fields = '__all__'
        read_only_fields = ['statut', 'approuve_par', 'created_by']

    def validate(self, data):
        if data.get('date_fin') and data.get('date_debut') and data['date_fin'] < data['date_debut']:
            raise serializers.ValidationError('La date de fin doit suivre la date de début.')
        return data


class PrimeSerializer(serializers.ModelSerializer):
    employe_nom = NomField(source='employe')
    type_display = serializers.CharField(source='get_type_display', read_only=True)

    class Meta:
        model = Prime
        fields = '__all__'
        read_only_fields = ['created_by']


class EmployeViewSet(ScopedViewSet):
    queryset = Employe.objects.select_related('magasin', 'user')
    serializer_class = EmployeSerializer
    audit_module = 'rh'
    perm_read = 'rh.voir'
    perm_write = 'rh.gerer'
    filterset_fields = ['magasin', 'statut', 'type_contrat', 'poste']
    search_fields = ['nom', 'prenoms', 'matricule', 'poste', 'telephone']
    export_fields = [('matricule', 'Matricule'), ('nom', 'Nom'), ('prenoms', 'Prénoms'), ('poste', 'Poste'),
                     ('magasin.nom', 'Magasin'), ('type_contrat', 'Contrat'), ('date_embauche', 'Embauche'),
                     ('telephone', 'Téléphone'), ('statut', 'Statut')]
    export_title = 'Personnel'


class _EmployeScoped(ScopedViewSet):
    magasin_field = 'employe__magasin'
    audit_module = 'rh'
    perm_read = 'rh.voir'
    perm_write = 'rh.gerer'


class PlanningViewSet(_EmployeScoped):
    queryset = Planning.objects.select_related('employe', 'caisse')
    serializer_class = PlanningSerializer
    filterset_fields = {'employe': ['exact'], 'date': ['exact', 'gte', 'lte'], 'caisse': ['exact']}
    pagination_class = None


class PresenceViewSet(_EmployeScoped):
    queryset = Presence.objects.select_related('employe')
    serializer_class = PresenceSerializer
    filterset_fields = {'employe': ['exact'], 'date': ['exact', 'gte', 'lte'], 'statut': ['exact']}

    @action(detail=False, methods=['post'])
    def pointer(self, request):
        """Pointage rapide arrivée/départ."""
        emp = Employe.objects.filter(pk=request.data.get('employe')).first()
        if not emp:
            raise BusinessError('Employé introuvable.')
        now = timezone.localtime()
        p, created = Presence.objects.get_or_create(employe=emp, date=now.date(),
                                                    defaults={'heure_arrivee': now.time()})
        if not created and not p.heure_depart:
            p.heure_depart = now.time()
        plan = Planning.objects.filter(employe=emp, date=now.date()).first()
        if created and plan and now.time() > plan.heure_debut:
            p.statut = 'retard'
        p.save()
        return Response(PresenceSerializer(p).data)


class CongeViewSet(_EmployeScoped):
    queryset = Conge.objects.select_related('employe', 'approuve_par')
    serializer_class = CongeSerializer
    filterset_fields = ['employe', 'statut', 'type']

    @action(detail=True, methods=['post'])
    def approuver(self, request, pk=None):
        c = self.get_object()
        if c.statut != 'demande':
            raise BusinessError('Demande déjà traitée.')
        c.statut = 'approuve'
        c.approuve_par = request.user
        c.save()
        if c.type == 'annuel':
            c.employe.solde_conges -= c.nb_jours
            c.employe.save(update_fields=['solde_conges'])
        log_action('approbation_conge', 'rh', c)
        return Response(CongeSerializer(c).data)

    @action(detail=True, methods=['post'])
    def rejeter(self, request, pk=None):
        c = self.get_object()
        if c.statut != 'demande':
            raise BusinessError('Demande déjà traitée.')
        c.statut = 'rejete'
        c.approuve_par = request.user
        c.save()
        log_action('rejet_conge', 'rh', c)
        return Response(CongeSerializer(c).data)


class PrimeViewSet(_EmployeScoped):
    queryset = Prime.objects.select_related('employe')
    serializer_class = PrimeSerializer
    filterset_fields = ['employe', 'type', 'statut', 'periode']


@api_view(['GET'])
def performances(request):
    """Performance des caissiers : CA, tickets, panier moyen, annulations, écarts de caisse."""
    if not (user_can(request.user, 'rh.voir') or user_can(request.user, 'bi.voir')):
        return Response({'detail': 'Droits insuffisants.'}, status=403)
    from apps.ventes.models import SessionCaisse, Vente
    d1 = parse_date(request.query_params.get('du') or '') or timezone.localdate() - timedelta(days=29)
    d2 = parse_date(request.query_params.get('au') or '') or timezone.localdate()
    qs = Vente.objects.filter(created_at__date__gte=d1, created_at__date__lte=d2)
    if not request.user.has_perm_code('multi_magasin') and request.user.magasin_id:
        qs = qs.filter(magasin_id=request.user.magasin_id)
    rows = (qs.values('caissier', 'caissier__first_name', 'caissier__last_name')
            .annotate(ca=Sum('total_ttc', filter=Q(statut='validee')), tickets=Count('id', filter=Q(statut='validee')),
                      annulations=Count('id', filter=Q(statut='annulee', validated_at__isnull=False)),
                      remises=Sum('total_remise', filter=Q(statut='validee'))).order_by('-ca'))
    result = []
    for r in rows:
        ecarts = SessionCaisse.objects.filter(caissier=r['caissier'], fermeture_at__date__gte=d1,
                                              fermeture_at__date__lte=d2).aggregate(e=Sum('ecart_especes'))['e'] or 0
        ca = float(r['ca'] or 0)
        result.append({'caissier_id': r['caissier'], 'caissier': f"{r['caissier__first_name']} {r['caissier__last_name']}",
                       'chiffre_affaires': ca, 'tickets': r['tickets'], 'panier_moyen': round(ca / r['tickets']) if r['tickets'] else 0,
                       'annulations': r['annulations'], 'remises': float(r['remises'] or 0), 'ecarts_caisse': float(ecarts),
                       'taux_annulation': round(r['annulations'] / (r['tickets'] + r['annulations']) * 100, 1)
                       if (r['tickets'] + r['annulations']) else 0})
    return Response({'du': d1.isoformat(), 'au': d2.isoformat(), 'caissiers': result})


@api_view(['GET'])
def tableau_bord_rh(request):
    if not user_can(request.user, 'rh.voir'):
        return Response({'detail': 'Droits insuffisants.'}, status=403)
    today = timezone.localdate()
    emp = Employe.objects.all()
    if not request.user.has_perm_code('multi_magasin') and request.user.magasin_id:
        emp = emp.filter(magasin_id=request.user.magasin_id)
    return Response({
        'effectif': emp.filter(statut__in=['actif', 'conge']).count(),
        'en_conge': Conge.objects.filter(employe__in=emp, statut='approuve', date_debut__lte=today,
                                         date_fin__gte=today).count(),
        'conges_en_attente': Conge.objects.filter(employe__in=emp, statut='demande').count(),
        'presents_aujourdhui': Presence.objects.filter(employe__in=emp, date=today,
                                                       statut__in=['present', 'retard']).count(),
        'retards_aujourdhui': Presence.objects.filter(employe__in=emp, date=today, statut='retard').count(),
        'planifies_aujourdhui': Planning.objects.filter(employe__in=emp, date=today).count(),
        'par_poste': list(emp.values('poste').annotate(n=Count('id')).order_by('-n')[:8]),
        'par_contrat': list(emp.values('type_contrat').annotate(n=Count('id'))),
        'masse_salariale': float(emp.filter(statut='actif').aggregate(t=Sum('salaire_base'))['t'] or 0),
        'fins_contrat_30j': EmployeSerializer(emp.filter(date_fin_contrat__gte=today,
                                                         date_fin_contrat__lte=today + timedelta(days=30)),
                                              many=True).data,
    })
