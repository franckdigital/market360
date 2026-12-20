import csv
import io
import re
import unicodedata
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Count, F, Prefetch, Q, Sum
from django.http import HttpResponse
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from apps.accounts.audit import log_action
from apps.core.exceptions import BusinessError
from apps.core.mixins import BaseViewSet
from apps.core.permissions import Can

from .barcodes import detect_type, generate_internal_ean13, generate_product_code
from .labels import build_labels_pdf
from .models import Categorie, CodeBarre, HistoriquePrix, Marque, PrixMagasin, Produit, Unite
from .serializers import (CategorieSerializer, CodeBarreSerializer, HistoriquePrixSerializer, MarqueSerializer,
                          PrixMagasinSerializer, ProduitLiteSerializer, ProduitSerializer, UniteSerializer)
from .services import find_by_code

LOOKUP_PERMS = ['produits.voir', 'ventes.vendre', 'inventaires.effectuer', 'receptions.effectuer', 'stocks.voir']


def _norm(s):
    s = unicodedata.normalize('NFKD', s or '').encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', ' ', s).strip()


class ProduitViewSet(BaseViewSet):
    serializer_class = ProduitSerializer
    audit_module = 'produits'
    perm_read = LOOKUP_PERMS
    perm_write = 'produits.gerer'
    perm_delete = 'produits.supprimer'
    perm_actions = {'lookup': LOOKUP_PERMS, 'catalogue_pos': LOOKUP_PERMS, 'importer': 'produits.importer',
                    'etiquettes': LOOKUP_PERMS, 'generer_code_barre': 'produits.gerer', 'doublons': 'produits.voir',
                    'historique_prix': 'produits.voir', 'modele_import': 'produits.importer'}
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    filterset_fields = ['categorie', 'marque', 'actif', 'fournisseur_principal', 'gere_peremption']
    search_fields = ['designation', 'code', 'codes_barres__code', 'marque__nom']
    ordering_fields = ['designation', 'prix_vente', 'prix_achat', 'created_at', 'code']
    export_fields = [('code', 'Code'), ('code_barre_principal', 'Code-barres'), ('designation', 'Désignation'),
                     ('categorie.nom', 'Catégorie'), ('marque.nom', 'Marque'), ('prix_achat', 'Prix achat'),
                     ('prix_vente', 'Prix vente TTC'), ('taxe.taux', 'TVA %'), ('stock_min', 'Stock min'),
                     ('emplacement', 'Emplacement'), ('actif', 'Actif')]
    export_title = 'Catalogue produits'

    def get_queryset(self):
        qs = (Produit.objects.select_related('categorie', 'categorie__parent', 'marque', 'unite', 'taxe',
                                             'fournisseur_principal')
              .prefetch_related('codes_barres', 'stocks', 'prix_magasins').distinct())
        etat = self.request.query_params.get('etat_stock')
        mag = self.request.query_params.get('magasin') or self.request.user.magasin_id
        if etat:
            stock_filter = Q(stocks__magasin_id=mag) if mag else Q()
            qs = qs.annotate(q=Sum('stocks__quantite', filter=stock_filter))
            if etat == 'rupture':
                qs = qs.filter(Q(q__lte=0) | Q(q__isnull=True))
            elif etat == 'faible':
                qs = qs.filter(q__gt=0, q__lte=F('stock_min'))
        return qs

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        if self.action in ('list', 'retrieve', 'lookup'):
            from apps.promotions.engine import promotions_actives
            mag = self.request.query_params.get('magasin') or self.request.user.magasin_id
            ctx['promos'] = promotions_actives(mag)
        return ctx

    def perform_update(self, serializer):
        inst = serializer.instance
        vd = serializer.validated_data
        price_changed = any(k in vd and vd[k] != getattr(inst, k) for k in ('prix_vente', 'prix_achat'))
        if price_changed and not self.request.user.has_perm_code('produits.modifier_prix'):
            raise BusinessError("Vous n'êtes pas autorisé à modifier les prix.", status_code=403)
        inst._motif_prix = self.request.data.get('motif_prix', '')
        obj = super().perform_update(serializer)
        if price_changed:
            log_action('modification_prix', 'produits', obj, niveau='warning', details={
                'prix_vente': str(obj.prix_vente), 'prix_achat': str(obj.prix_achat)})
        return obj

    def perform_destroy(self, instance):
        if instance.mouvements.exists():
            instance.actif = False
            instance.save(update_fields=['actif'])
            log_action('desactivation', 'produits', instance, niveau='warning')
            return
        super().perform_destroy(instance)

    @action(detail=False)
    def lookup(self, request):
        """Identification d'un produit à partir d'un code scanné (caisse, inventaire, réception)."""
        from apps.promotions.engine import calculer_prix
        from apps.stocks.services import stock_disponible
        produit, qte = find_by_code(request.query_params.get('code'))
        if not produit:
            return Response({'detail': 'Produit inconnu', 'code': request.query_params.get('code'),
                             'inconnu': True}, status=404)
        mag = request.query_params.get('magasin') or request.user.magasin_id
        client = None
        if request.query_params.get('client'):
            from apps.clients.models import Client
            client = Client.objects.filter(pk=request.query_params['client']).first()
        prix = calculer_prix(produit, qte, mag, client)
        data = ProduitSerializer(produit, context=self.get_serializer_context()).data
        data.update({
            'quantite_scan': float(qte),
            'prix_applique': float(prix['prix_unitaire']),
            'stock_magasin': float(stock_disponible(produit, mag)) if mag else None,
            'inactif': not produit.actif,
        })
        return Response(data)

    @action(detail=False)
    def catalogue_pos(self, request):
        """Catalogue complet allégé (mis en cache par la caisse pour le mode hors connexion)."""
        mag = request.query_params.get('magasin') or request.user.magasin_id
        qs = Produit.objects.filter(actif=True).select_related('taxe', 'categorie').prefetch_related(
            'codes_barres', Prefetch('prix_magasins', queryset=PrixMagasin.objects.filter(magasin_id=mag or 0)))
        data = []
        for p in qs:
            d = ProduitLiteSerializer(p).data
            pm = next(iter(p.prix_magasins.all()), None)
            if pm:
                d['prix_vente'] = float(pm.prix_vente)
            data.append(d)
        return Response(data)

    @action(detail=True, methods=['post'])
    def generer_code_barre(self, request, pk=None):
        produit = self.get_object()
        code = generate_internal_ean13()
        principal = not produit.codes_barres.exists()
        cb = CodeBarre.objects.create(produit=produit, code=code, type='EAN13', principal=principal, libelle='Interne')
        log_action('generation_code_barre', 'produits', produit, details={'code': code})
        return Response(CodeBarreSerializer(cb).data, status=201)

    @action(detail=True)
    def historique_prix(self, request, pk=None):
        produit = self.get_object()
        return Response(HistoriquePrixSerializer(produit.historique_prix.all()[:100], many=True).data)

    @action(detail=False, methods=['post'])
    def etiquettes(self, request):
        from apps.organisation.models import Parametres
        from apps.promotions.engine import prix_base
        items = request.data.get('items') or []
        mag = request.data.get('magasin') or request.user.magasin_id
        produits = {p.id: p for p in Produit.objects.filter(id__in=[i.get('id') for i in items])
                    .prefetch_related('codes_barres', 'prix_magasins')}
        rows = [(produits[i['id']], i.get('copies', 1), prix_base(produits[i['id']], mag))
                for i in items if i.get('id') in produits]
        if not rows:
            raise BusinessError('Aucun produit sélectionné.')
        pdf = build_labels_pdf(rows, Parametres.get().symbole_devise)
        resp = HttpResponse(pdf, content_type='application/pdf')
        resp['Content-Disposition'] = 'attachment; filename="etiquettes.pdf"'
        return resp

    @action(detail=False)
    def doublons(self, request):
        groups = defaultdict(list)
        for p in Produit.objects.filter(actif=True).only('id', 'designation', 'code'):
            groups[_norm(p.designation)].append({'id': p.id, 'designation': p.designation, 'code': p.code})
        return Response([{'cle': k, 'produits': v} for k, v in groups.items() if len(v) > 1])

    @action(detail=False)
    def modele_import(self, request):
        from apps.core.exports import build_xlsx
        headers = ['designation', 'code_barre', 'categorie', 'marque', 'unite', 'prix_achat', 'prix_vente',
                   'tva', 'stock_min', 'stock_max', 'emplacement', 'stock_initial']
        content = build_xlsx('Modele import produits', headers, [
            ['Riz parfumé 5kg', '6191234567890', 'Épicerie', 'Uncle Bens', 'PCE', 3500, 4500, 18, 10, 100, 'A1', 50]])
        resp = HttpResponse(content, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        resp['Content-Disposition'] = 'attachment; filename="modele_import_produits.xlsx"'
        return resp

    @action(detail=False, methods=['post'])
    def importer(self, request):
        """Import Excel/CSV avec détection des doublons (par code-barres puis par désignation)."""
        f = request.FILES.get('fichier')
        if not f:
            raise BusinessError('Aucun fichier reçu.')
        mode = request.data.get('mode', 'ignorer')  # ignorer | mettre_a_jour
        magasin_id = request.data.get('magasin') or request.user.magasin_id
        rows = _read_rows(f)
        if not rows:
            raise BusinessError('Fichier vide ou illisible.')
        from apps.organisation.models import Magasin, Taxe
        from apps.stocks.services import entree
        magasin = Magasin.objects.filter(pk=magasin_id).first()
        taxes = {float(t.taux): t for t in Taxe.objects.all()}
        defaut_taxe = Taxe.objects.filter(par_defaut=True).first()
        rapport = {'crees': 0, 'mis_a_jour': 0, 'ignores': 0, 'erreurs': []}
        existing_names = {_norm(n): i for i, n in Produit.objects.values_list('id', 'designation')}
        for idx, row in enumerate(rows, start=2):
            try:
                with transaction.atomic():
                    nom = str(row.get('designation') or '').strip()
                    if not nom:
                        continue
                    code_barre = str(row.get('code_barre') or '').strip().replace('.0', '')
                    produit = None
                    if code_barre:
                        produit, _ = find_by_code(code_barre)
                    if not produit and _norm(nom) in existing_names:
                        produit = Produit.objects.get(pk=existing_names[_norm(nom)])
                    if produit and mode != 'mettre_a_jour':
                        rapport['ignores'] += 1
                        continue
                    cat = None
                    if row.get('categorie'):
                        cat, _ = Categorie.objects.get_or_create(nom=str(row['categorie']).strip(), parent=None)
                    marque = None
                    if row.get('marque'):
                        marque, _ = Marque.objects.get_or_create(nom=str(row['marque']).strip())
                    unite = None
                    if row.get('unite'):
                        unite, _ = Unite.objects.get_or_create(code=str(row['unite']).strip().upper()[:10],
                                                               defaults={'nom': str(row['unite']).strip()})
                    tva = _num(row.get('tva'), None)
                    values = {
                        'designation': nom, 'categorie': cat, 'marque': marque, 'unite': unite,
                        'prix_achat': _num(row.get('prix_achat')), 'prix_vente': _num(row.get('prix_vente')),
                        'taxe': taxes.get(float(tva)) if tva is not None else defaut_taxe,
                        'stock_min': _num(row.get('stock_min')), 'stock_max': _num(row.get('stock_max')),
                        'emplacement': str(row.get('emplacement') or '')[:60],
                    }
                    if produit:
                        for k, v in values.items():
                            if v not in (None, ''):
                                setattr(produit, k, v)
                        produit.save()
                        rapport['mis_a_jour'] += 1
                    else:
                        produit = Produit.objects.create(code=generate_product_code(), created_by=request.user,
                                                         **values)
                        existing_names[_norm(nom)] = produit.id
                        rapport['crees'] += 1
                        stock_init = _num(row.get('stock_initial'))
                        if magasin and stock_init > 0:
                            entree(produit, magasin, stock_init, 'stock_initial', user=request.user,
                                   reference='IMPORT', motif='Stock initial (import)')
                    if code_barre and not CodeBarre.objects.filter(code=code_barre).exists():
                        CodeBarre.objects.create(produit=produit, code=code_barre, type=detect_type(code_barre),
                                                 principal=not produit.codes_barres.exists())
            except Exception as e:  # noqa
                rapport['erreurs'].append({'ligne': idx, 'erreur': str(e)[:200]})
        log_action('import', 'produits', details=rapport)
        return Response(rapport)


def _num(v, default=Decimal('0')):
    if v in (None, ''):
        return default
    try:
        return Decimal(str(v).replace(' ', '').replace(',', '.'))
    except InvalidOperation:
        return default


def _read_rows(f):
    name = f.name.lower()
    if name.endswith(('.xlsx', '.xlsm')):
        from openpyxl import load_workbook
        wb = load_workbook(f, read_only=True, data_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        # Recherche de la ligne d'en-tête (contenant « designation »)
        start = next((i for i, r in enumerate(rows) if r and any(str(c or '').strip().lower() == 'designation'
                                                                  for c in r)), 0)
        headers = [str(h or '').strip().lower() for h in rows[start]]
        return [dict(zip(headers, r)) for r in rows[start + 1:] if r and any(c not in (None, '') for c in r)]
    text = f.read().decode('utf-8-sig', errors='ignore')
    dialect = csv.Sniffer().sniff(text[:2000], delimiters=';,\t') if text else csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    return [{(k or '').strip().lower(): v for k, v in r.items()} for r in reader]


class CategorieViewSet(BaseViewSet):
    serializer_class = CategorieSerializer
    audit_module = 'produits'
    perm_read = None
    perm_write = 'produits.gerer'
    pagination_class = None
    search_fields = ['nom']

    def get_queryset(self):
        return Categorie.objects.select_related('parent').annotate(nb_produits=Count('produits'))


class MarqueViewSet(BaseViewSet):
    queryset = Marque.objects.all()
    serializer_class = MarqueSerializer
    audit_module = 'produits'
    perm_write = 'produits.gerer'
    pagination_class = None
    search_fields = ['nom']


class UniteViewSet(BaseViewSet):
    queryset = Unite.objects.all()
    serializer_class = UniteSerializer
    audit_module = 'produits'
    perm_write = 'produits.gerer'
    pagination_class = None


class CodeBarreViewSet(BaseViewSet):
    queryset = CodeBarre.objects.select_related('produit')
    serializer_class = CodeBarreSerializer
    audit_module = 'produits'
    perm_read = 'produits.voir'
    perm_write = 'produits.gerer'
    filterset_fields = ['produit', 'type']
    search_fields = ['code']

    def perform_create(self, serializer):
        obj = super().perform_create(serializer)
        if obj.principal:
            CodeBarre.objects.filter(produit=obj.produit).exclude(pk=obj.pk).update(principal=False)


class PrixMagasinViewSet(BaseViewSet):
    queryset = PrixMagasin.objects.select_related('magasin', 'produit').order_by('produit__designation', 'magasin__nom')
    serializer_class = PrixMagasinSerializer
    audit_module = 'promotions'
    perm_read = 'produits.voir'
    perm_write = 'produits.modifier_prix'
    filterset_fields = ['produit', 'magasin']


class HistoriquePrixViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    queryset = HistoriquePrix.objects.select_related('produit', 'user')
    serializer_class = HistoriquePrixSerializer
    permission_classes = [Can.code('produits.voir', 'promotions.voir')]
    filterset_fields = ['produit', 'user']
    search_fields = ['produit__designation']
