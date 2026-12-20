from rest_framework import serializers

from .models import Client, MouvementPoints


class ClientSerializer(serializers.ModelSerializer):
    niveau_display = serializers.CharField(source='get_niveau_display', read_only=True)
    valeur_points = serializers.SerializerMethodField()
    nom_complet = serializers.CharField(source='__str__', read_only=True)

    class Meta:
        model = Client
        fields = '__all__'
        read_only_fields = ['code', 'carte_fidelite', 'points', 'niveau', 'total_achats', 'nb_visites',
                            'derniere_visite', 'created_by']

    def get_valeur_points(self, obj):
        from .services import valeur_points
        return valeur_points(obj.points)


class MouvementPointsSerializer(serializers.ModelSerializer):
    type_display = serializers.CharField(source='get_type_display', read_only=True)
    vente_numero = serializers.CharField(source='vente.numero', read_only=True, default=None)

    class Meta:
        model = MouvementPoints
        fields = '__all__'
