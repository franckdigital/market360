from datetime import date

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import action, api_view
from rest_framework.response import Response

from apps.accounts.audit import log_action
from apps.core.exceptions import BusinessError
from apps.core.exports import build_pdf, build_xlsx, pdf_response
from apps.core.mixins import BaseViewSet
from apps.core.permissions import user_can
from apps.core.utils import dec

from .models import CompteComptable, Ecriture, Exercice, Journal, LigneEcriture
from .services import creer_ecriture


class CompteComptableSerializer(serializers.ModelSerializer):
    class Meta:
        model = CompteComptable
        fields = '__all__'
        read_only_fields = ['classe']


class JournalSerializer(serializers.ModelSerializer):
    nb_ecritures = serializers.IntegerField(source='ecritures.count', read_only=True)

    class Meta:
        model = Journal
        fields = '__all__'


class LigneEcritureSerializer(serializers.ModelSerializer):
    compte_numero = serializers.CharField(source='compte.numero', read_only=True)
    compte_intitule = serializers.CharField(source='compte.intitule', read_only=True)

    class Meta:
        model = LigneEcriture
        fields = ['id', 'compte', 'compte_numero', 'compte_intitule', 'libelle', 'debit', 'credit', 'tiers']


class EcritureSerializer(serializers.ModelSerializer):
    lignes = LigneEcritureSerializer(many=True, read_only=True)
    journal_code = serializers.CharField(source='journal.code', read_only=True)
    total_debit = serializers.DecimalField(max_digits=16, decimal_places=2, read_only=True)
    total_credit = serializers.DecimalField(max_digits=16, decimal_places=2, read_only=True)

    class Meta:
        model = Ecriture
        fields = '__all__'


class ExerciceSerializer(serializers.ModelSerializer):
    class Meta:
        model = Exercice
        fields = '__all__'


def _periode(request):
    today = timezone.localdate()
    d1 = request.query_params.get('du') or date(today.year, 1, 1).isoformat()
    d2 = request.query_params.get('au') or today.isoformat()
    return d1, d2


class CompteComptableViewSet(BaseViewSet):
    queryset = CompteComptable.objects.all()
    serializer_class = CompteComptableSerializer
    audit_module = 'comptabilite'
    perm_read = 'comptabilite.voir'
    perm_write = 'comptabilite.gerer'
    filterset_fields = ['classe', 'actif']
    search_fields = ['numero', 'intitule']
    pagination_class = None
    export_fields = [('numero', 'Numéro'), ('intitule', 'Intitulé'), ('classe', 'Classe')]
    export_title = 'Plan comptable'

    def perform_destroy(self, instance):
        if instance.lignes.exists():
            raise BusinessError('Compte mouvementé : désactivez-le plutôt.')
        super().perform_destroy(instance)


class JournalViewSet(BaseViewSet):
    queryset = Journal.objects.all()
    serializer_class = JournalSerializer
    audit_module = 'comptabilite'
    perm_read = 'comptabilite.voir'
    perm_write = 'comptabilite.gerer'
    pagination_class = None


class ExerciceViewSet(BaseViewSet):
    queryset = Exercice.objects.all()
    serializer_class = ExerciceSerializer
    audit_module = 'comptabilite'
    perm_read = 'comptabilite.voir'
    perm_write = 'comptabilite.gerer'
    pagination_class = None


class EcritureViewSet(BaseViewSet):
    queryset = Ecriture.objects.select_related('journal').prefetch_related('lignes__compte')
    serializer_class = EcritureSerializer
    audit_module = 'comptabilite'
    perm_read = 'comptabilite.voir'
    perm_write = 'comptabilite.gerer'
    filterset_fields = {'journal': ['exact'], 'journal__code': ['exact'], 'date': ['gte', 'lte'],
                        'automatique': ['exact'], 'magasin': ['exact'], 'source_type': ['exact']}
    search_fields = ['numero', 'libelle', 'piece']
    http_method_names = ['get', 'post', 'delete', 'head', 'options']
    export_fields = [('date', 'Date'), ('numero', 'N°'), ('journal.code', 'Journal'), ('piece', 'Pièce'),
                     ('libelle', 'Libellé'), ('total_debit', 'Débit'), ('total_credit', 'Crédit')]
    export_title = 'Journal des ecritures'

    def create(self, request, *args, **kwargs):
        """Saisie manuelle d'une écriture d'opérations diverses (doit être équilibrée)."""
        lignes = request.data.get('lignes') or []
        if len(lignes) < 2:
            raise BusinessError('Une écriture comporte au moins deux lignes.')
        comptes = {str(c.id): c.numero for c in CompteComptable.objects.filter(id__in=[l.get('compte') for l in lignes])}
        data = [(comptes.get(str(l.get('compte'))), dec(l.get('debit') or 0), dec(l.get('credit') or 0),
                 l.get('libelle', ''), l.get('tiers', '')) for l in lignes]
        if any(n is None for n, *_ in data):
            raise BusinessError('Compte comptable invalide.')
        e = creer_ecriture(request.data.get('journal_code') or 'OD', request.data.get('date') or timezone.localdate(),
                           request.data.get('libelle') or 'Écriture manuelle', data,
                           piece=request.data.get('piece', ''), user=request.user, automatique=False)
        log_action('saisie_ecriture', 'comptabilite', e)
        return Response(EcritureSerializer(e).data, status=201)

    def perform_destroy(self, instance):
        if instance.automatique:
            raise BusinessError('Les écritures automatiques ne peuvent pas être supprimées : passez une contre-passation.')
        super().perform_destroy(instance)


def _soldes(d1, d2, extra=Q()):
    qs = (LigneEcriture.objects.filter(Q(ecriture__date__gte=d1, ecriture__date__lte=d2) & extra)
          .values('compte__numero', 'compte__intitule', 'compte__classe')
          .annotate(debit=Sum('debit'), credit=Sum('credit')).order_by('compte__numero'))
    return [{'numero': r['compte__numero'], 'intitule': r['compte__intitule'], 'classe': r['compte__classe'],
             'debit': float(r['debit'] or 0), 'credit': float(r['credit'] or 0),
             'solde': float((r['debit'] or 0) - (r['credit'] or 0))} for r in qs]


def _guard(request):
    if not user_can(request.user, 'comptabilite.voir'):
        return Response({'detail': 'Droits insuffisants.'}, status=403)


def _export(request, title, headers, rows):
    fmt = request.query_params.get('fmt')
    if fmt == 'xlsx':
        from django.http import HttpResponse
        resp = HttpResponse(build_xlsx(title, headers, rows),
                            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        resp['Content-Disposition'] = f'attachment; filename="{title}.xlsx"'
        return resp
    if fmt == 'pdf':
        return pdf_response(build_pdf(title, headers, rows), f'{title}.pdf')
    return None


@api_view(['GET'])
def balance(request):
    if (r := _guard(request)):
        return r
    d1, d2 = _periode(request)
    data = _soldes(d1, d2)
    rows = [[x['numero'], x['intitule'], x['debit'], x['credit'], max(x['solde'], 0), max(-x['solde'], 0)] for x in data]
    exp = _export(request, f'Balance generale {d1} au {d2}',
                  ['Compte', 'Intitulé', 'Débit', 'Crédit', 'Solde débiteur', 'Solde créditeur'], rows)
    if exp:
        return exp
    return Response({'du': d1, 'au': d2, 'comptes': data,
                     'total_debit': sum(x['debit'] for x in data), 'total_credit': sum(x['credit'] for x in data)})


@api_view(['GET'])
def grand_livre(request):
    if (r := _guard(request)):
        return r
    d1, d2 = _periode(request)
    numero = request.query_params.get('compte')
    qs = LigneEcriture.objects.filter(ecriture__date__gte=d1, ecriture__date__lte=d2).select_related(
        'ecriture__journal', 'compte').order_by('compte__numero', 'ecriture__date', 'id')
    if numero:
        qs = qs.filter(compte__numero__startswith=numero)
    comptes, rows = {}, []
    for l in qs[:5000]:
        c = comptes.setdefault(l.compte.numero, {'numero': l.compte.numero, 'intitule': l.compte.intitule,
                                                 'lignes': [], 'debit': 0, 'credit': 0, 'solde': 0})
        c['debit'] += float(l.debit)
        c['credit'] += float(l.credit)
        c['solde'] += float(l.debit - l.credit)
        c['lignes'].append({'date': l.ecriture.date.isoformat(), 'journal': l.ecriture.journal.code,
                            'numero': l.ecriture.numero, 'piece': l.ecriture.piece, 'libelle': l.libelle,
                            'debit': float(l.debit), 'credit': float(l.credit), 'solde': c['solde']})
        rows.append([l.compte.numero, l.ecriture.date.strftime('%d/%m/%Y'), l.ecriture.journal.code, l.ecriture.piece,
                     l.libelle, float(l.debit), float(l.credit), c['solde']])
    exp = _export(request, f'Grand livre {d1} au {d2}',
                  ['Compte', 'Date', 'Jnl', 'Pièce', 'Libellé', 'Débit', 'Crédit', 'Solde'], rows)
    return exp or Response({'du': d1, 'au': d2, 'comptes': list(comptes.values())})


RUBRIQUES_CR = [
    ('Ventes de marchandises', 'produit', ['701']), ('Remises accordées', 'produit', ['7019']),
    ('Produits divers', 'produit', ['75']),
    ('Achats de marchandises', 'charge', ['601']), ('Variation de stocks', 'charge', ['6031']),
    ('Autres achats', 'charge', ['604', '605', '608']), ('Transports', 'charge', ['61']),
    ('Services extérieurs', 'charge', ['62', '63']), ('Impôts et taxes', 'charge', ['64']),
    ('Autres charges', 'charge', ['65']), ('Charges de personnel', 'charge', ['66']),
]


@api_view(['GET'])
def compte_resultat(request):
    if (r := _guard(request)):
        return r
    d1, d2 = _periode(request)
    soldes = [s for s in _soldes(d1, d2) if s['classe'] in (6, 7)]
    rubriques = []
    for libelle, nature, prefixes in RUBRIQUES_CR:
        montant = sum((-s['solde'] if nature == 'produit' else s['solde']) for s in soldes
                      if any(s['numero'].startswith(p) for p in prefixes)
                      and not (libelle == 'Ventes de marchandises' and s['numero'].startswith('7019')))
        rubriques.append({'libelle': libelle, 'nature': nature, 'montant': montant})
    produits = sum(-s['solde'] for s in soldes if s['classe'] == 7)
    charges = sum(s['solde'] for s in soldes if s['classe'] == 6)
    ventes = next(r['montant'] for r in rubriques if r['libelle'] == 'Ventes de marchandises')
    achats = sum(r['montant'] for r in rubriques if r['libelle'] in ('Achats de marchandises', 'Variation de stocks'))
    data = {'du': d1, 'au': d2, 'rubriques': rubriques, 'total_produits': produits, 'total_charges': charges,
            'marge_commerciale': ventes - achats, 'resultat': produits - charges}
    exp = _export(request, f'Compte de resultat {d1} au {d2}', ['Rubrique', 'Nature', 'Montant'],
                  [[r['libelle'], r['nature'], r['montant']] for r in rubriques] +
                  [['Marge commerciale', '', data['marge_commerciale']], ['RÉSULTAT NET', '', data['resultat']]])
    return exp or Response(data)


@api_view(['GET'])
def bilan(request):
    if (r := _guard(request)):
        return r
    d2 = request.query_params.get('au') or timezone.localdate().isoformat()
    soldes = _soldes('1900-01-01', d2)
    resultat = sum(-s['solde'] for s in soldes if s['classe'] in (6, 7))

    def somme(prefixes, signe=1, cond=None):
        return sum(signe * s['solde'] for s in soldes if any(s['numero'].startswith(p) for p in prefixes)
                   and (cond is None or cond(s)))
    actif = [
        {'libelle': 'Immobilisations', 'montant': somme(['2'])},
        {'libelle': 'Stocks de marchandises', 'montant': somme(['3'])},
        {'libelle': 'Créances clients et autres', 'montant': somme(['41', '42', '4452', '409'],
                                                                   cond=lambda s: s['solde'] > 0)},
        {'libelle': 'Trésorerie — banques', 'montant': somme(['52'])},
        {'libelle': 'Trésorerie — monnaie électronique', 'montant': somme(['55'])},
        {'libelle': 'Trésorerie — caisses', 'montant': somme(['57', '585'])},
    ]
    passif = [
        {'libelle': 'Capital et réserves', 'montant': somme(['10', '11', '12'], -1)},
        {'libelle': "Résultat de l'exercice", 'montant': resultat},
        {'libelle': 'Emprunts', 'montant': somme(['16'], -1)},
        {'libelle': 'Dettes fournisseurs', 'montant': somme(['40'], -1, cond=lambda s: s['solde'] < 0)},
        {'libelle': 'Dettes fiscales (TVA…)', 'montant': somme(['443', '444', '447'], -1)},
        {'libelle': 'Autres dettes', 'montant': somme(['419', '422', '47'], -1, cond=lambda s: s['solde'] < 0)},
    ]
    data = {'au': d2, 'actif': actif, 'passif': passif, 'total_actif': sum(a['montant'] for a in actif),
            'total_passif': sum(p['montant'] for p in passif)}
    exp = _export(request, f'Bilan au {d2}', ['Poste', 'Montant'],
                  [['ACTIF', '']] + [[a['libelle'], a['montant']] for a in actif] + [['Total actif', data['total_actif']],
                                                                                   ['PASSIF', '']] +
                  [[p['libelle'], p['montant']] for p in passif] + [['Total passif', data['total_passif']]])
    return exp or Response(data)


@api_view(['GET'])
def declaration_tva(request):
    if (r := _guard(request)):
        return r
    d1, d2 = _periode(request)
    s = {x['numero']: x for x in _soldes(d1, d2, Q(compte__numero__in=['4431', '4452']))}
    collectee = -s.get('4431', {}).get('solde', 0)
    deductible = s.get('4452', {}).get('solde', 0)
    return Response({'du': d1, 'au': d2, 'tva_collectee': collectee, 'tva_deductible': deductible,
                     'tva_a_payer': collectee - deductible})


@api_view(['GET'])
def tableau_bord_compta(request):
    if (r := _guard(request)):
        return r
    d1, d2 = _periode(request)
    soldes = _soldes(d1, d2)
    cumul = _soldes('1900-01-01', d2)
    produits = sum(-s['solde'] for s in soldes if s['classe'] == 7)
    charges = sum(s['solde'] for s in soldes if s['classe'] == 6)
    return Response({
        'du': d1, 'au': d2, 'produits': produits, 'charges': charges, 'resultat': produits - charges,
        'nb_ecritures': Ecriture.objects.filter(date__gte=d1, date__lte=d2).count(),
        'tresorerie': sum(s['solde'] for s in cumul if s['classe'] == 5),
        'dettes_fournisseurs': -sum(s['solde'] for s in cumul if s['numero'].startswith('40')),
        'par_journal': [{'journal': j.code, 'intitule': j.intitule,
                         'nb': j.ecritures.filter(date__gte=d1, date__lte=d2).count()} for j in Journal.objects.all()],
    })
