from django.conf import settings
from django.db import models


class CommandeClient(models.Model):
    """Commande passée en ligne (site / application). Elle devient une vente (canal en ligne) à la livraison."""
    STATUTS = [('nouvelle', 'Nouvelle'), ('confirmee', 'Confirmée'), ('en_preparation', 'En préparation'),
               ('prete', 'Prête'), ('en_livraison', 'En livraison'), ('livree', 'Livrée'), ('annulee', 'Annulée')]
    MODES_LIVRAISON = [('retrait', 'Retrait en magasin'), ('livraison', 'Livraison à domicile')]
    MODES_PAIEMENT = [('a_la_livraison', 'Paiement à la livraison / au retrait'), ('orange_money', 'Orange Money'),
                      ('mtn_momo', 'MTN MoMo'), ('moov_money', 'Moov Money'), ('wave', 'Wave')]
    numero = models.CharField(max_length=30, unique=True)
    magasin = models.ForeignKey('organisation.Magasin', on_delete=models.PROTECT, related_name='commandes_en_ligne')
    client = models.ForeignKey('clients.Client', null=True, blank=True, on_delete=models.SET_NULL,
                               related_name='commandes_en_ligne')
    nom_client = models.CharField(max_length=150)
    telephone = models.CharField(max_length=30)
    email = models.EmailField(blank=True)
    mode_livraison = models.CharField(max_length=10, choices=MODES_LIVRAISON, default='retrait')
    adresse_livraison = models.CharField(max_length=255, blank=True)
    creneau = models.CharField(max_length=60, blank=True)
    mode_paiement = models.CharField(max_length=15, choices=MODES_PAIEMENT, default='a_la_livraison')
    paye = models.BooleanField(default=False)
    statut = models.CharField(max_length=15, choices=STATUTS, default='nouvelle', db_index=True)
    total_brut = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_remise = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_ht = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_tva = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    frais_livraison = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_ttc = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    note = models.CharField(max_length=255, blank=True)
    vente = models.OneToOneField('ventes.Vente', null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name='commande_en_ligne')
    traite_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    motif_annulation = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    livree_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.numero

    @property
    def total_a_payer(self):
        return self.total_ttc + self.frais_livraison


class LigneCommandeClient(models.Model):
    commande = models.ForeignKey(CommandeClient, on_delete=models.CASCADE, related_name='lignes')
    produit = models.ForeignKey('catalogue.Produit', on_delete=models.PROTECT)
    designation = models.CharField(max_length=200)
    quantite = models.DecimalField(max_digits=12, decimal_places=3)
    prix_unitaire = models.DecimalField(max_digits=14, decimal_places=2)
    remise = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    promotion = models.ForeignKey('promotions.Promotion', null=True, blank=True, on_delete=models.SET_NULL)
    taux_tva = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    montant_ht = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    montant_tva = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    montant_ttc = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    preparee = models.BooleanField(default=False)
