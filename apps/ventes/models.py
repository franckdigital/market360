import uuid

from django.conf import settings
from django.db import models

MODES_PAIEMENT = [
    ('especes', 'Espèces'), ('orange_money', 'Orange Money'), ('mtn_momo', 'MTN MoMo'),
    ('moov_money', 'Moov Money'), ('wave', 'Wave'), ('carte', 'Carte bancaire'),
]
MODES_MOBILE = {'orange_money', 'mtn_momo', 'moov_money', 'wave'}


class SessionCaisse(models.Model):
    """Session d'un caissier sur un poste de caisse : de l'ouverture à la clôture validée."""
    STATUTS = [('ouverte', 'Ouverte'), ('fermee', 'Fermée — en attente de validation'),
               ('cloturee', 'Clôturée (définitive)')]
    MODES_FERMETURE = [('normale', 'Fermeture normale'), ('releve', 'Relève (passage à une autre caissière)'),
                       ('reprise', 'Reprise par une autre caissière (caissière indisponible)'),
                       ('auto', 'Fermeture automatique (caisse non fermée par la caissière)')]
    reference = models.CharField(max_length=30, unique=True)
    caisse = models.ForeignKey('organisation.Caisse', on_delete=models.PROTECT, related_name='sessions')
    magasin = models.ForeignKey('organisation.Magasin', on_delete=models.PROTECT, related_name='sessions_caisse')
    caissier = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='sessions_caisse')
    statut = models.CharField(max_length=10, choices=STATUTS, default='ouverte', db_index=True)
    fond_initial = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    ouverture_at = models.DateTimeField(auto_now_add=True)
    fermeture_at = models.DateTimeField(null=True, blank=True)
    especes_comptees = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    billetage = models.JSONField(default=dict, blank=True)
    especes_theoriques = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    ecart_especes = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    rapport = models.JSONField(default=dict, blank=True, help_text='Instantané figé du rapport de clôture')
    observations = models.TextField(blank=True)
    justification_ecart = models.TextField(blank=True)
    cloture_validee_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                            related_name='+')
    cloturee_at = models.DateTimeField(null=True, blank=True)
    # Rotation des caissières
    mode_fermeture = models.CharField(max_length=10, choices=MODES_FERMETURE, default='normale')
    fermee_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    session_precedente = models.OneToOneField('self', null=True, blank=True, on_delete=models.SET_NULL,
                                              related_name='session_suivante')

    class Meta:
        ordering = ['-ouverture_at']

    def __str__(self):
        return self.reference


class Vente(models.Model):
    STATUTS = [('en_attente', 'Panier en attente'), ('attente_paiement', 'Paiement en attente'),
               ('validee', 'Validée'), ('annulee', 'Annulée')]
    CANAUX = [('caisse', 'Caisse'), ('en_ligne', 'Commande en ligne')]
    numero = models.CharField('N° ticket', max_length=30, unique=True)
    client_uuid = models.UUIDField(default=uuid.uuid4, unique=True,
                                   help_text='Identifiant généré par la caisse : empêche les doublons (hors ligne)')
    canal = models.CharField(max_length=10, choices=CANAUX, default='caisse')
    session = models.ForeignKey(SessionCaisse, null=True, blank=True, on_delete=models.PROTECT, related_name='ventes')
    caisse = models.ForeignKey('organisation.Caisse', null=True, blank=True, on_delete=models.PROTECT,
                               related_name='ventes')
    magasin = models.ForeignKey('organisation.Magasin', on_delete=models.PROTECT, related_name='ventes')
    caissier = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='ventes')
    client = models.ForeignKey('clients.Client', null=True, blank=True, on_delete=models.SET_NULL, related_name='ventes')
    statut = models.CharField(max_length=20, choices=STATUTS, default='attente_paiement', db_index=True)
    total_brut = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_remise = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    remise_fidelite = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_ht = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_tva = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_ttc = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    montant_recu = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    monnaie_rendue = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    cout_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    points_gagnes = models.IntegerField(default=0)
    points_utilises = models.IntegerField(default=0)
    remise_autorisee_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                             on_delete=models.SET_NULL, related_name='+')
    hors_ligne = models.BooleanField(default=False)
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(db_index=True)
    validated_at = models.DateTimeField(null=True, blank=True, db_index=True)
    nb_impressions = models.PositiveSmallIntegerField(default=0)
    # Annulation (la vente initiale est conservée : traçabilité complète)
    annulee_at = models.DateTimeField(null=True, blank=True)
    annulee_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='+')
    annulation_autorisee_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                                 on_delete=models.SET_NULL, related_name='+')
    motif_annulation = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['magasin', 'statut', 'validated_at'])]

    def __str__(self):
        return self.numero

    @property
    def montant_paye(self):
        return sum((p.montant for p in self.paiements.all() if p.statut == 'confirme'), 0)

    @property
    def marge(self):
        return self.total_ht - self.cout_total


class LigneVente(models.Model):
    vente = models.ForeignKey(Vente, on_delete=models.CASCADE, related_name='lignes')
    produit = models.ForeignKey('catalogue.Produit', on_delete=models.PROTECT, related_name='lignes_vente')
    designation = models.CharField(max_length=200)
    code_barre = models.CharField(max_length=64, blank=True)
    quantite = models.DecimalField(max_digits=12, decimal_places=3)
    prix_unitaire = models.DecimalField(max_digits=14, decimal_places=2)
    remise = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    remise_manuelle = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    promotion = models.ForeignKey('promotions.Promotion', null=True, blank=True, on_delete=models.SET_NULL)
    libelle_promotion = models.CharField(max_length=150, blank=True)
    taux_tva = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    montant_ht = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    montant_tva = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    montant_ttc = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    cout_unitaire = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    quantite_retournee = models.DecimalField(max_digits=12, decimal_places=3, default=0)

    class Meta:
        ordering = ['id']


class Paiement(models.Model):
    STATUTS = [('en_attente', 'En attente'), ('confirme', 'Confirmé'), ('echoue', 'Échoué'), ('annule', 'Annulé')]
    vente = models.ForeignKey(Vente, on_delete=models.CASCADE, related_name='paiements')
    mode = models.CharField(max_length=15, choices=MODES_PAIEMENT)
    montant = models.DecimalField(max_digits=14, decimal_places=2, help_text='Montant affecté à la vente')
    montant_recu = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    monnaie_rendue = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    statut = models.CharField(max_length=12, choices=STATUTS, default='en_attente')
    transaction = models.OneToOneField('paiements.TransactionMobileMoney', null=True, blank=True,
                                       on_delete=models.PROTECT, related_name='paiement')
    reference_externe = models.CharField(max_length=80, blank=True, help_text='N° autorisation TPE…')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']

    @property
    def est_mobile(self):
        return self.mode in MODES_MOBILE


class Retour(models.Model):
    reference = models.CharField(max_length=30, unique=True)
    vente = models.ForeignKey(Vente, on_delete=models.PROTECT, related_name='retours')
    session = models.ForeignKey(SessionCaisse, null=True, blank=True, on_delete=models.PROTECT, related_name='retours')
    motif = models.CharField(max_length=255)
    mode_remboursement = models.CharField(max_length=15, choices=MODES_PAIEMENT, default='especes')
    montant_ht = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    montant_tva = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    montant_rembourse = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    statut_remboursement = models.CharField(max_length=12, default='effectue',
                                            help_text='effectue | a_effectuer (Mobile Money)')
    effectue_par = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    autorise_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.reference


class LigneRetour(models.Model):
    retour = models.ForeignKey(Retour, on_delete=models.CASCADE, related_name='lignes')
    ligne_vente = models.ForeignKey(LigneVente, on_delete=models.PROTECT, related_name='retours')
    quantite = models.DecimalField(max_digits=12, decimal_places=3)
    montant_ttc = models.DecimalField(max_digits=14, decimal_places=2)
    remis_en_stock = models.BooleanField(default=True)


class ScanSession(models.Model):
    """Appairage téléphone ↔ caisse : le téléphone devient le lecteur de codes-barres du poste."""
    code = models.CharField(max_length=8, unique=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='scan_sessions')
    caisse = models.ForeignKey('organisation.Caisse', null=True, blank=True, on_delete=models.SET_NULL)
    contexte = models.CharField(max_length=20, default='caisse')
    # Collègues autorisés (par la caissière en poste ou un responsable) à scanner pour cette caisse
    invites = models.JSONField(default=list, blank=True)
    actif = models.BooleanField(default=True)
    telephone_connecte_at = models.DateTimeField(null=True, blank=True)
    dernier_scan_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()


class ScanEvent(models.Model):
    session = models.ForeignKey(ScanSession, on_delete=models.CASCADE, related_name='events')
    code_barre = models.CharField(max_length=64)
    quantite = models.DecimalField(max_digits=10, decimal_places=3, default=1)
    produit = models.ForeignKey('catalogue.Produit', null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']
