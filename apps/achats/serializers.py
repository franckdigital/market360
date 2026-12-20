from rest_framework import serializers
from apps.core.fields import NomField

from .models import (BonCommande, FactureFournisseur, Fournisseur, LigneCommande, LigneReception, Reception,
                     ReglementFournisseur)


class FournisseurSerializer(serializers.ModelSerializer):
    solde = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    nb_commandes = serializers.IntegerField(source='commandes.count', read_only=True)
    code = serializers.CharField(required=False, allow_blank=True)

    class Meta:
        model = Fournisseur
        fields = '__all__'
        read_only_fields = ['created_by']

    def create(self, validated):
        if not validated.get('code'):
            from apps.core.models import next_reference
            validated['code'] = next_reference('FRN', width=4)
        return super().create(validated)


class LigneCommandeSerializer(serializers.ModelSerializer):
    produit_nom = serializers.CharField(source='produit.designation', read_only=True)
    produit_code = serializers.CharField(source='produit.code', read_only=True)
    reliquat = serializers.DecimalField(max_digits=14, decimal_places=3, read_only=True)
    id = serializers.IntegerField(required=False)

    class Meta:
        model = LigneCommande
        fields = ['id', 'produit', 'produit_nom', 'produit_code', 'quantite', 'prix_unitaire', 'quantite_recue',
                  'reliquat']
        read_only_fields = ['quantite_recue']


class BonCommandeSerializer(serializers.ModelSerializer):
    lignes = LigneCommandeSerializer(many=True)
    fournisseur_nom = serializers.CharField(source='fournisseur.raison_sociale', read_only=True)
    magasin_nom = serializers.CharField(source='magasin.nom', read_only=True)
    statut_display = serializers.CharField(source='get_statut_display', read_only=True)
    montant_ht = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    taux_reception = serializers.FloatField(read_only=True)
    valide_par_nom = NomField(source='valide_par', default=None)
    created_by_nom = NomField(source='created_by', default=None)

    class Meta:
        model = BonCommande
        fields = '__all__'
        read_only_fields = ['reference', 'statut', 'valide_par', 'date_validation', 'created_by', 'motif_annulation']

    def validate_lignes(self, lignes):
        if not lignes:
            raise serializers.ValidationError('Ajoutez au moins une ligne.')
        for l in lignes:
            if l['quantite'] <= 0:
                raise serializers.ValidationError('Les quantités doivent être positives.')
        return lignes

    def create(self, validated):
        from apps.core.models import next_reference
        lignes = validated.pop('lignes')
        validated['reference'] = next_reference('BC', daily=True)
        bc = BonCommande.objects.create(**validated)
        for l in lignes:
            l.pop('id', None)
            LigneCommande.objects.create(commande=bc, **l)
        return bc

    def update(self, instance, validated):
        if instance.statut not in ('brouillon', 'a_valider', 'rejete'):
            raise serializers.ValidationError('Seule une demande non validée peut être modifiée.')
        lignes = validated.pop('lignes', None)
        instance = super().update(instance, validated)
        if lignes is not None:
            instance.lignes.all().delete()
            for l in lignes:
                l.pop('id', None)
                LigneCommande.objects.create(commande=instance, **l)
        return instance


class LigneReceptionSerializer(serializers.ModelSerializer):
    produit_nom = serializers.CharField(source='produit.designation', read_only=True)
    produit_code_barre = serializers.CharField(source='produit.code_barre_principal', read_only=True)
    gere_peremption = serializers.BooleanField(source='produit.gere_peremption', read_only=True)
    ecart = serializers.DecimalField(max_digits=14, decimal_places=3, read_only=True)
    etat = serializers.CharField(read_only=True)

    class Meta:
        model = LigneReception
        fields = '__all__'
        read_only_fields = ['reception', 'produit', 'ligne_commande', 'quantite_commandee']


class ReceptionSerializer(serializers.ModelSerializer):
    lignes = LigneReceptionSerializer(many=True, read_only=True)
    fournisseur_nom = serializers.CharField(source='fournisseur.raison_sociale', read_only=True)
    magasin_nom = serializers.CharField(source='magasin.nom', read_only=True)
    commande_reference = serializers.CharField(source='commande.reference', read_only=True, default=None)
    statut_display = serializers.CharField(source='get_statut_display', read_only=True)
    montant_ht = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    created_by_nom = NomField(source='created_by', default=None)
    nb_lignes = serializers.IntegerField(source='lignes.count', read_only=True)

    class Meta:
        model = Reception
        fields = '__all__'
        read_only_fields = ['reference', 'statut', 'valide_par', 'date_reception', 'created_by']


class ReglementSerializer(serializers.ModelSerializer):
    compte_nom = serializers.CharField(source='compte.nom', read_only=True)
    mode_display = serializers.CharField(source='get_mode_display', read_only=True)

    class Meta:
        model = ReglementFournisseur
        fields = '__all__'
        read_only_fields = ['reference', 'created_by']


class FactureSerializer(serializers.ModelSerializer):
    fournisseur_nom = serializers.CharField(source='fournisseur.raison_sociale', read_only=True)
    reception_reference = serializers.CharField(source='reception.reference', read_only=True, default=None)
    reste_a_payer = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    statut_display = serializers.CharField(source='get_statut_display', read_only=True)
    reglements = ReglementSerializer(many=True, read_only=True)

    class Meta:
        model = FactureFournisseur
        fields = '__all__'
        read_only_fields = ['reference', 'montant_paye', 'statut', 'created_by']

    def validate(self, data):
        ht = data.get('montant_ht', getattr(self.instance, 'montant_ht', 0)) or 0
        tva = data.get('montant_tva', getattr(self.instance, 'montant_tva', 0)) or 0
        if not data.get('montant_ttc'):
            data['montant_ttc'] = ht + tva
        return data

    def create(self, validated):
        from apps.core.models import next_reference
        validated['reference'] = next_reference('FF', width=6)
        return super().create(validated)
