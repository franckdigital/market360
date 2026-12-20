from django.db.models import Sum
from rest_framework import serializers
from apps.core.fields import NomField

from apps.core.utils import dec

from .barcodes import detect_type, generate_internal_ean13, generate_product_code
from .models import Categorie, CodeBarre, HistoriquePrix, Marque, PrixMagasin, Produit, Unite


class CategorieSerializer(serializers.ModelSerializer):
    parent_nom = serializers.CharField(source='parent.nom', read_only=True, default=None)
    nb_produits = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Categorie
        fields = '__all__'


class MarqueSerializer(serializers.ModelSerializer):
    class Meta:
        model = Marque
        fields = '__all__'


class UniteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Unite
        fields = '__all__'


class CodeBarreSerializer(serializers.ModelSerializer):
    class Meta:
        model = CodeBarre
        fields = '__all__'

    def validate(self, data):
        if not data.get('type') and data.get('code'):
            data['type'] = detect_type(data['code'])
        return data


class PrixMagasinSerializer(serializers.ModelSerializer):
    magasin_nom = serializers.CharField(source='magasin.nom', read_only=True)
    produit_nom = serializers.CharField(source='produit.designation', read_only=True)

    class Meta:
        model = PrixMagasin
        fields = '__all__'


class HistoriquePrixSerializer(serializers.ModelSerializer):
    user_nom = NomField(source='user', default=None)
    produit_nom = serializers.CharField(source='produit.designation', read_only=True)

    class Meta:
        model = HistoriquePrix
        fields = '__all__'


class ProduitSerializer(serializers.ModelSerializer):
    def to_representation(self, instance):
        data = super().to_representation(instance)
        # URL relative : fonctionne derrière le proxy, en HTTPS et depuis un téléphone du réseau local
        data['photo'] = instance.photo.url if instance.photo else None
        return data

    categorie_nom = serializers.CharField(source='categorie.nom', read_only=True, default=None)
    marque_nom = serializers.CharField(source='marque.nom', read_only=True, default=None)
    unite_code = serializers.CharField(source='unite.code', read_only=True, default=None)
    fournisseur_nom = serializers.CharField(source='fournisseur_principal.raison_sociale', read_only=True, default=None)
    taux_tva = serializers.DecimalField(max_digits=5, decimal_places=2, read_only=True)
    codes_barres = CodeBarreSerializer(many=True, read_only=True)
    code_barre_principal = serializers.CharField(read_only=True)
    code_barre = serializers.CharField(write_only=True, required=False, allow_blank=True)
    generer_code_barre = serializers.BooleanField(write_only=True, required=False, default=False)
    code = serializers.CharField(required=False, allow_blank=True)
    stock = serializers.SerializerMethodField()
    prix_promo = serializers.SerializerMethodField()
    promotion = serializers.SerializerMethodField()
    marge = serializers.SerializerMethodField()
    taux_marge = serializers.SerializerMethodField()

    class Meta:
        model = Produit
        fields = '__all__'
        read_only_fields = ['created_by']

    def _magasin_id(self):
        req = self.context.get('request')
        if not req:
            return None
        return req.query_params.get('magasin') or getattr(req.user, 'magasin_id', None)

    def get_stock(self, obj):
        mag = self._magasin_id()
        stocks = list(obj.stocks.all())
        if mag:
            s = next((x for x in stocks if str(x.magasin_id) == str(mag)), None)
            return float(s.quantite) if s else 0
        return float(sum((x.quantite for x in stocks), dec(0)))

    def _promo(self, obj):
        if not hasattr(obj, '_promo_cache'):
            from apps.promotions.engine import prix_promo_affiche
            promos = self.context.get('promos')
            obj._promo_cache = prix_promo_affiche(obj, self._magasin_id(), promos)
        return obj._promo_cache

    def get_prix_promo(self, obj):
        prix, _ = self._promo(obj)
        return float(prix) if prix is not None else None

    def get_promotion(self, obj):
        _, promo = self._promo(obj)
        return promo.nom if promo else None

    def get_marge(self, obj):
        tva = dec(obj.taux_tva)
        ht = dec(obj.prix_vente) / (1 + tva / 100)
        return float(round(ht - dec(obj.prix_achat), 2))

    def get_taux_marge(self, obj):
        if not obj.prix_achat:
            return None
        return round(self.get_marge(obj) / float(obj.prix_achat) * 100, 1)

    def validate(self, data):
        code_barre = (data.get('code_barre') or '').strip()
        if code_barre:
            qs = CodeBarre.objects.filter(code=code_barre)
            if self.instance:
                qs = qs.exclude(produit=self.instance)
            if qs.exists():
                raise serializers.ValidationError({'code_barre': f'Code-barres déjà attribué à « {qs.first().produit} ».'})
        if data.get('prix_vente') is not None and data['prix_vente'] < 0:
            raise serializers.ValidationError({'prix_vente': 'Prix invalide.'})
        return data

    def create(self, validated):
        code_barre = (validated.pop('code_barre', '') or '').strip()
        generer = validated.pop('generer_code_barre', False)
        if not validated.get('code'):
            validated['code'] = generate_product_code()
        if not validated.get('taxe'):
            from apps.organisation.models import Taxe
            validated['taxe'] = Taxe.objects.filter(par_defaut=True).first()
        produit = super().create(validated)
        if code_barre or generer:
            code = code_barre or generate_internal_ean13()
            CodeBarre.objects.create(produit=produit, code=code, type=detect_type(code) if code_barre else 'EAN13',
                                     principal=True, libelle='' if code_barre else 'Interne')
        return produit

    def update(self, instance, validated):
        code_barre = (validated.pop('code_barre', '') or '').strip()
        validated.pop('generer_code_barre', None)
        if not validated.get('code'):
            validated.pop('code', None)
        produit = super().update(instance, validated)
        if code_barre and code_barre != produit.code_barre_principal:
            produit.codes_barres.update(principal=False)
            CodeBarre.objects.update_or_create(code=code_barre, defaults={
                'produit': produit, 'principal': True, 'type': detect_type(code_barre)})
        return produit


class ProduitLiteSerializer(serializers.ModelSerializer):
    """Version légère pour la caisse et le catalogue hors ligne."""
    code_barre_principal = serializers.CharField(read_only=True)
    codes = serializers.SerializerMethodField()
    taux_tva = serializers.DecimalField(max_digits=5, decimal_places=2, read_only=True)
    categorie_nom = serializers.CharField(source='categorie.nom', read_only=True, default=None)
    categorie_couleur = serializers.CharField(source='categorie.couleur', read_only=True, default=None)

    class Meta:
        model = Produit
        fields = ['id', 'code', 'designation', 'prix_vente', 'taux_tva', 'code_barre_principal', 'codes',
                  'categorie', 'categorie_nom', 'categorie_couleur', 'photo', 'vendu_au_poids', 'actif']

    def get_codes(self, obj):
        return [{'code': c.code, 'quantite': float(c.quantite)} for c in obj.codes_barres.all()]
