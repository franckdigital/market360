from rest_framework import serializers
from apps.core.fields import NomField

from .models import LigneRetour, LigneVente, Paiement, Retour, SessionCaisse, Vente


class SessionCaisseSerializer(serializers.ModelSerializer):
    caisse_nom = serializers.CharField(source='caisse.nom', read_only=True)
    magasin_nom = serializers.CharField(source='magasin.nom', read_only=True)
    caissier_nom = NomField(source='caissier')
    statut_display = serializers.CharField(source='get_statut_display', read_only=True)
    valide_par_nom = NomField(source='cloture_validee_par', default=None)
    fermee_par_nom = NomField(source='fermee_par', default=None)
    mode_fermeture_display = serializers.CharField(source='get_mode_fermeture_display', read_only=True)
    precedente_reference = serializers.CharField(source='session_precedente.reference', read_only=True, default=None)
    precedente_caissier = NomField(source='session_precedente.caissier', default=None)
    nb_ventes = serializers.SerializerMethodField()
    total_ventes = serializers.SerializerMethodField()

    class Meta:
        model = SessionCaisse
        fields = '__all__'

    def _validees(self, obj):
        if not hasattr(obj, '_v'):
            from django.db.models import Count, Sum
            obj._v = obj.ventes.filter(statut='validee').aggregate(n=Count('id'), t=Sum('total_ttc'))
        return obj._v

    def get_nb_ventes(self, obj):
        return self._validees(obj)['n']

    def get_total_ventes(self, obj):
        return float(self._validees(obj)['t'] or 0)


class LigneVenteSerializer(serializers.ModelSerializer):
    unite = serializers.CharField(source='produit.unite.code', read_only=True, default=None)

    class Meta:
        model = LigneVente
        exclude = ['vente', 'cout_unitaire']


class PaiementSerializer(serializers.ModelSerializer):
    mode_display = serializers.CharField(source='get_mode_display', read_only=True)
    statut_display = serializers.CharField(source='get_statut_display', read_only=True)
    transaction_detail = serializers.SerializerMethodField()

    class Meta:
        model = Paiement
        exclude = ['vente']

    def get_transaction_detail(self, obj):
        tx = obj.transaction
        if not tx:
            return None
        return {'id': tx.id, 'reference': tx.reference, 'statut': tx.statut, 'statut_display': tx.get_statut_display(),
                'qr_payload': tx.qr_payload, 'url_paiement': tx.url_paiement, 'instructions': tx.instructions,
                'reference_operateur': tx.reference_operateur, 'telephone': tx.telephone,
                'expire_at': tx.expire_at, 'message_erreur': tx.message_erreur}


class VenteListSerializer(serializers.ModelSerializer):
    caissier_nom = NomField(source='caissier')
    client_nom = NomField(source='client', default=None)
    caisse_nom = serializers.CharField(source='caisse.nom', read_only=True, default=None)
    magasin_nom = serializers.CharField(source='magasin.nom', read_only=True)
    statut_display = serializers.CharField(source='get_statut_display', read_only=True)
    modes = serializers.SerializerMethodField()
    nb_articles = serializers.SerializerMethodField()

    class Meta:
        model = Vente
        fields = ['id', 'numero', 'canal', 'statut', 'statut_display', 'magasin_nom', 'caisse_nom', 'caissier_nom',
                  'client', 'client_nom', 'total_ttc', 'total_remise', 'created_at', 'validated_at', 'modes',
                  'nb_articles', 'hors_ligne', 'session']

    def get_modes(self, obj):
        return sorted({p.mode for p in obj.paiements.all() if p.statut in ('confirme', 'en_attente', 'annule')})

    def get_nb_articles(self, obj):
        return float(sum((l.quantite for l in obj.lignes.all()), 0))


class RetourSerializer(serializers.ModelSerializer):
    vente_numero = serializers.CharField(source='vente.numero', read_only=True)
    effectue_par_nom = NomField(source='effectue_par')
    autorise_par_nom = NomField(source='autorise_par', default=None)
    mode_display = serializers.CharField(source='get_mode_remboursement_display', read_only=True)
    lignes = serializers.SerializerMethodField()

    class Meta:
        model = Retour
        fields = '__all__'

    def get_lignes(self, obj):
        return [{'designation': l.ligne_vente.designation, 'quantite': float(l.quantite),
                 'montant_ttc': float(l.montant_ttc), 'remis_en_stock': l.remis_en_stock}
                for l in obj.lignes.select_related('ligne_vente')]


class VenteSerializer(VenteListSerializer):
    lignes = LigneVenteSerializer(many=True, read_only=True)
    paiements = PaiementSerializer(many=True, read_only=True)
    retours = RetourSerializer(many=True, read_only=True)
    client_detail = serializers.SerializerMethodField()
    annulee_par_nom = NomField(source='annulee_par', default=None)
    annulation_autorisee_par_nom = NomField(source='annulation_autorisee_par', default=None)
    remise_autorisee_par_nom = NomField(source='remise_autorisee_par', default=None)
    session_reference = serializers.CharField(source='session.reference', read_only=True, default=None)

    class Meta:
        model = Vente
        exclude = ['cout_total']

    def get_client_detail(self, obj):
        c = obj.client
        if not c:
            return None
        return {'id': c.id, 'nom': str(c), 'telephone': c.telephone, 'points': c.points, 'niveau': c.niveau,
                'carte_fidelite': c.carte_fidelite}
