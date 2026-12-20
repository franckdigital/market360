from rest_framework import serializers

from .models import Promotion


class PromotionSerializer(serializers.ModelSerializer):
    statut = serializers.CharField(read_only=True)
    type_display = serializers.CharField(source='get_type_display', read_only=True)
    produits_detail = serializers.SerializerMethodField()
    categories_detail = serializers.SerializerMethodField()
    magasins_detail = serializers.SerializerMethodField()

    class Meta:
        model = Promotion
        fields = '__all__'
        read_only_fields = ['created_by']

    def get_produits_detail(self, obj):
        return [{'id': p.id, 'designation': p.designation} for p in obj.produits.all()[:50]]

    def get_categories_detail(self, obj):
        return [{'id': c.id, 'nom': c.nom} for c in obj.categories.all()]

    def get_magasins_detail(self, obj):
        return [{'id': m.id, 'nom': m.nom} for m in obj.magasins.all()]

    def validate(self, data):
        d1 = data.get('date_debut', getattr(self.instance, 'date_debut', None))
        d2 = data.get('date_fin', getattr(self.instance, 'date_fin', None))
        if d1 and d2 and d2 < d1:
            raise serializers.ValidationError({'date_fin': 'La date de fin doit suivre la date de début.'})
        t = data.get('type', getattr(self.instance, 'type', None))
        v = data.get('valeur', getattr(self.instance, 'valeur', 0))
        if t in ('pourcentage', 'quantite') and not (0 < v <= 100):
            raise serializers.ValidationError({'valeur': 'Le pourcentage doit être compris entre 0 et 100.'})
        return data
