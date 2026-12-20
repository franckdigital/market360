from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedModel

OPERATEURS = [('orange_money', 'Orange Money'), ('mtn_momo', 'MTN Mobile Money'), ('moov_money', 'Moov Money'),
              ('wave', 'Wave')]


class OperateurMobileMoney(models.Model):
    INTEGRATIONS = [('api', 'API (demande de paiement)'), ('qr', 'QR code marchand'),
                    ('manuel', 'Validation manuelle encadrée')]
    code = models.CharField(max_length=20, choices=OPERATEURS, unique=True)
    nom = models.CharField(max_length=60)
    actif = models.BooleanField(default=True)
    numero_marchand = models.CharField(max_length=40, blank=True)
    frais_pourcentage = models.DecimalField(max_digits=5, decimal_places=2, default=1)
    couleur = models.CharField(max_length=9, default='#f97316')
    integration = models.CharField(max_length=10, choices=INTEGRATIONS, default='api')
    compte_tresorerie = models.ForeignKey('tresorerie.CompteTresorerie', null=True, blank=True,
                                          on_delete=models.SET_NULL, related_name='+')
    delai_reversement_jours = models.PositiveSmallIntegerField(default=1)

    class Meta:
        ordering = ['nom']

    def __str__(self):
        return self.nom


class TransactionMobileMoney(models.Model):
    STATUTS = [('en_attente', 'En attente de confirmation'), ('confirmee', 'Confirmée'), ('echouee', 'Échouée'),
               ('expiree', 'Expirée'), ('annulee', 'Annulée'), ('a_rembourser', 'À rembourser'),
               ('remboursee', 'Remboursée')]
    MODES_CONFIRMATION = [('api', 'Vérification API'), ('webhook', 'Notification opérateur'),
                          ('manuelle', 'Validation manuelle'), ('simulation', 'Simulation (sandbox)'),
                          ('releve', 'Relevé opérateur')]
    reference = models.CharField(max_length=40, unique=True)
    operateur = models.ForeignKey(OperateurMobileMoney, on_delete=models.PROTECT, related_name='transactions')
    montant = models.DecimalField(max_digits=14, decimal_places=2)
    frais = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    telephone = models.CharField(max_length=30, blank=True)
    statut = models.CharField(max_length=15, choices=STATUTS, default='en_attente', db_index=True)
    reference_operateur = models.CharField(max_length=80, null=True, blank=True, unique=True)
    vente = models.ForeignKey('ventes.Vente', null=True, blank=True, on_delete=models.SET_NULL,
                              related_name='transactions_momo')
    commande = models.ForeignKey('ecommerce.CommandeClient', null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name='transactions_momo')
    magasin = models.ForeignKey('organisation.Magasin', null=True, blank=True, on_delete=models.SET_NULL)
    qr_payload = models.TextField(blank=True)
    url_paiement = models.URLField(max_length=500, blank=True)
    instructions = models.CharField(max_length=255, blank=True)
    payload_initiation = models.JSONField(default=dict, blank=True)
    payload_confirmation = models.JSONField(default=dict, blank=True)
    mode_confirmation = models.CharField(max_length=12, choices=MODES_CONFIRMATION, blank=True)
    valide_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    motif_validation = models.CharField(max_length=255, blank=True)
    message_erreur = models.CharField(max_length=255, blank=True)
    reversement = models.ForeignKey('Reversement', null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='transactions')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    expire_at = models.DateTimeField(null=True, blank=True)
    confirmee_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.reference} {self.operateur} {self.montant}'


class Reversement(TimeStampedModel):
    STATUTS = [('en_attente', 'En attente'), ('recu', 'Reçu en banque'), ('annule', 'Annulé')]
    reference = models.CharField(max_length=30, unique=True)
    operateur = models.ForeignKey(OperateurMobileMoney, on_delete=models.PROTECT, related_name='reversements')
    compte_destination = models.ForeignKey('tresorerie.CompteTresorerie', null=True, blank=True,
                                           on_delete=models.SET_NULL, related_name='+')
    date = models.DateField()
    montant_brut = models.DecimalField(max_digits=16, decimal_places=2)
    frais = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    montant_net = models.DecimalField(max_digits=16, decimal_places=2)
    reference_operateur = models.CharField(max_length=80, blank=True)
    statut = models.CharField(max_length=12, choices=STATUTS, default='recu')
    observations = models.TextField(blank=True)

    class Meta:
        ordering = ['-date']

    def __str__(self):
        return self.reference


class ReleveOperateur(TimeStampedModel):
    operateur = models.ForeignKey(OperateurMobileMoney, on_delete=models.PROTECT, related_name='releves')
    date_debut = models.DateField()
    date_fin = models.DateField()
    fichier = models.FileField(upload_to='releves/', null=True, blank=True)
    nb_lignes = models.PositiveIntegerField(default=0)
    nb_rapprochees = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['-date_fin']


class LigneReleve(models.Model):
    STATUTS = [('rapprochee', 'Rapprochée'), ('ecart_montant', 'Écart de montant'), ('non_trouvee', 'Non trouvée')]
    releve = models.ForeignKey(ReleveOperateur, on_delete=models.CASCADE, related_name='lignes')
    reference_operateur = models.CharField(max_length=80)
    date = models.DateTimeField(null=True, blank=True)
    montant = models.DecimalField(max_digits=14, decimal_places=2)
    frais = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    telephone = models.CharField(max_length=30, blank=True)
    type = models.CharField(max_length=20, default='paiement')
    statut = models.CharField(max_length=15, choices=STATUTS, default='non_trouvee')
    transaction = models.ForeignKey(TransactionMobileMoney, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='lignes_releve')
