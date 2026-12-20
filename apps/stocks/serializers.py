from rest_framework import serializers
from apps.core.fields import NomField

from .models import Inventaire, LigneInventaire, LigneTransfert, Lot, MouvementStock, Stock, Transfert


class StockSerializer(serializers.ModelSerializer):
    produit_nom = serializers.CharField(source='produit.designation', read_only=True)
    produit_code = serializers.CharField(source='produit.code', read_only=True)
    code_barre = serializers.CharField(source='produit.code_barre_principal', read_only=True)
    categorie_nom = serializers.CharField(source='produit.categorie.nom', read_only=True, default=None)
    magasin_nom = serializers.CharField(source='magasin.nom', read_only=True)
    stock_min = serializers.DecimalField(source='produit.stock_min', max_digits=12, decimal_places=3, read_only=True)
    stock_max = serializers.DecimalField(source='produit.stock_max', max_digits=12, decimal_places=3, read_only=True)
    prix_achat = serializers.DecimalField(source='produit.prix_achat', max_digits=14, decimal_places=2, read_only=True)
    emplacement = serializers.CharField(source='produit.emplacement', read_only=True)
    valeur = serializers.SerializerMethodField()
    etat = serializers.SerializerMethodField()
    disponible = serializers.DecimalField(max_digits=14, decimal_places=3, read_only=True)

    class Meta:
        model = Stock
        fields = '__all__'

    def get_valeur(self, obj):
        return float(obj.quantite * obj.produit.prix_achat)

    def get_etat(self, obj):
        if obj.quantite <= 0:
            return 'rupture'
        if obj.produit.stock_min and obj.quantite <= obj.produit.stock_min:
            return 'faible'
        if obj.produit.stock_max and obj.quantite > obj.produit.stock_max:
            return 'surstock'
        return 'normal'


class LotSerializer(serializers.ModelSerializer):
    produit_nom = serializers.CharField(source='produit.designation', read_only=True)
    magasin_nom = serializers.CharField(source='magasin.nom', read_only=True)
    jours_restants = serializers.SerializerMethodField()
    valeur = serializers.SerializerMethodField()
    statut_display = serializers.CharField(source='get_statut_display', read_only=True)

    class Meta:
        model = Lot
        fields = '__all__'

    def get_jours_restants(self, obj):
        from django.utils import timezone
        if not obj.date_peremption:
            return None
        return (obj.date_peremption - timezone.localdate()).days

    def get_valeur(self, obj):
        return float(obj.quantite_restante * obj.produit.prix_achat)


class MouvementStockSerializer(serializers.ModelSerializer):
    produit_nom = serializers.CharField(source='produit.designation', read_only=True)
    magasin_nom = serializers.CharField(source='magasin.nom', read_only=True)
    type_display = serializers.CharField(source='get_type_display', read_only=True)
    user_nom = NomField(source='user', default=None)
    numero_lot = serializers.CharField(source='lot.numero_lot', read_only=True, default=None)

    class Meta:
        model = MouvementStock
        fields = '__all__'


class LigneTransfertSerializer(serializers.ModelSerializer):
    produit_nom = serializers.CharField(source='produit.designation', read_only=True)

    class Meta:
        model = LigneTransfert
        fields = ['id', 'produit', 'produit_nom', 'quantite', 'quantite_recue']
        read_only_fields = ['quantite_recue']


class TransfertSerializer(serializers.ModelSerializer):
    lignes = LigneTransfertSerializer(many=True)
    magasin_source_nom = serializers.CharField(source='magasin_source.nom', read_only=True)
    magasin_destination_nom = serializers.CharField(source='magasin_destination.nom', read_only=True)
    statut_display = serializers.CharField(source='get_statut_display', read_only=True)
    created_by_nom = NomField(source='created_by', default=None)

    class Meta:
        model = Transfert
        fields = '__all__'
        read_only_fields = ['reference', 'statut', 'date_expedition', 'date_reception', 'recu_par', 'created_by']

    def validate(self, data):
        src = data.get('magasin_source', getattr(self.instance, 'magasin_source', None))
        dst = data.get('magasin_destination', getattr(self.instance, 'magasin_destination', None))
        if src and dst and src == dst:
            raise serializers.ValidationError('Les magasins source et destination doivent être différents.')
        if 'lignes' in data and not data['lignes']:
            raise serializers.ValidationError('Ajoutez au moins un produit.')
        return data

    def create(self, validated):
        from apps.core.models import next_reference
        lignes = validated.pop('lignes')
        validated['reference'] = next_reference('TR', daily=True)
        t = Transfert.objects.create(**validated)
        for l in lignes:
            LigneTransfert.objects.create(transfert=t, **l)
        return t

    def update(self, instance, validated):
        if instance.statut != 'brouillon':
            raise serializers.ValidationError('Transfert déjà expédié.')
        lignes = validated.pop('lignes', None)
        instance = super().update(instance, validated)
        if lignes is not None:
            instance.lignes.all().delete()
            for l in lignes:
                LigneTransfert.objects.create(transfert=instance, **l)
        return instance


class LigneInventaireSerializer(serializers.ModelSerializer):
    produit_nom = serializers.CharField(source='produit.designation', read_only=True)
    code_barre = serializers.CharField(source='produit.code_barre_principal', read_only=True)
    ecart = serializers.DecimalField(max_digits=14, decimal_places=3, read_only=True)
    valeur_ecart = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    compte_par_nom = NomField(source='compte_par', default=None)

    class Meta:
        model = LigneInventaire
        fields = '__all__'
        read_only_fields = ['inventaire', 'stock_theorique', 'cout_unitaire', 'compte_par']


class InventaireSerializer(serializers.ModelSerializer):
    magasin_nom = serializers.CharField(source='magasin.nom', read_only=True)
    categorie_nom = serializers.CharField(source='categorie.nom', read_only=True, default=None)
    statut_display = serializers.CharField(source='get_statut_display', read_only=True)
    created_by_nom = NomField(source='created_by', default=None)
    valide_par_nom = NomField(source='valide_par', default=None)
    resume = serializers.SerializerMethodField()

    class Meta:
        model = Inventaire
        fields = '__all__'
        read_only_fields = ['reference', 'statut', 'valide_par', 'date_validation', 'created_by']

    def get_resume(self, obj):
        lignes = list(obj.lignes.all())
        ecarts = [l for l in lignes if l.ecart != 0]
        return {
            'nb_lignes': len(lignes),
            'nb_ecarts': len(ecarts),
            'valeur_ecart': float(sum((l.valeur_ecart for l in lignes), 0)),
            'ecart_positif': float(sum((l.valeur_ecart for l in lignes if l.ecart > 0), 0)),
            'ecart_negatif': float(sum((l.valeur_ecart for l in lignes if l.ecart < 0), 0)),
        }
