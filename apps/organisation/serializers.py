from rest_framework import serializers
from apps.core.fields import NomField

from .models import Caisse, Magasin, Parametres, Taxe


class ParametresSerializer(serializers.ModelSerializer):
    class Meta:
        model = Parametres
        fields = '__all__'


class MagasinSerializer(serializers.ModelSerializer):
    responsable_nom = NomField(source='responsable', default=None)
    type_display = serializers.CharField(source='get_type_display', read_only=True)
    nb_caisses = serializers.IntegerField(source='caisses.count', read_only=True)

    class Meta:
        model = Magasin
        fields = '__all__'
        read_only_fields = ['created_by']


class TaxeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Taxe
        fields = '__all__'


class CaisseSerializer(serializers.ModelSerializer):
    magasin_nom = serializers.CharField(source='magasin.nom', read_only=True)
    caissier_nom = NomField(source='caissier_attitre', default=None)
    type_display = serializers.CharField(source='get_type_display', read_only=True)
    session_ouverte = serializers.SerializerMethodField()

    class Meta:
        model = Caisse
        fields = '__all__'
        read_only_fields = ['created_by']

    def get_session_ouverte(self, obj):
        s = obj.sessions.filter(statut='ouverte').select_related('caissier').first()
        return {'id': s.id, 'reference': s.reference, 'caissier': str(s.caissier)} if s else None
