import datetime
from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedModel


class Parametres(models.Model):
    """Paramètres généraux de l'enseigne (singleton)."""
    OFFRES = [('starter', 'SuperMarket Starter'), ('business', 'SuperMarket Business'),
              ('enterprise', 'SuperMarket Enterprise')]
    nom_enseigne = models.CharField(max_length=150, default='Market360')
    slogan = models.CharField(max_length=200, blank=True, default='Votre supermarché intelligent')
    logo = models.ImageField(upload_to='parametres/', null=True, blank=True)
    adresse = models.CharField(max_length=255, blank=True)
    telephone = models.CharField(max_length=50, blank=True)
    email = models.EmailField(blank=True)
    ncc = models.CharField('N° compte contribuable', max_length=50, blank=True)
    rccm = models.CharField(max_length=50, blank=True)
    devise = models.CharField(max_length=10, default='XOF')
    symbole_devise = models.CharField(max_length=10, default='FCFA')
    offre = models.CharField(max_length=20, choices=OFFRES, default='enterprise')
    ticket_entete = models.TextField(blank=True, default='Merci de votre visite !')
    ticket_pied = models.TextField(blank=True, default='Les marchandises vendues ne sont ni reprises ni échangées sans ticket.')
    # Fidélité
    fidelite_active = models.BooleanField(default=True)
    fidelite_tranche = models.PositiveIntegerField('Montant donnant 1 point', default=1000)
    fidelite_valeur_point = models.PositiveIntegerField('Valeur d’un point (FCFA)', default=5)
    seuil_argent = models.PositiveIntegerField(default=100000)
    seuil_or = models.PositiveIntegerField(default=500000)
    seuil_platine = models.PositiveIntegerField(default=1500000)
    # Contrôles
    remise_max_caissier_pct = models.DecimalField(max_digits=5, decimal_places=2, default=5)
    tolerance_ecart_caisse = models.PositiveIntegerField(default=500)
    # Journée de caisse
    heure_ouverture_caisse = models.TimeField(
        "Heure d'ouverture des caisses", default=datetime.time(7, 30),
        help_text="Aucune caisse ne peut être ouverte avant cette heure")
    heure_fermeture_auto = models.TimeField(
        'Heure de fermeture automatique', default=datetime.time(23, 59),
        help_text="Les caisses restées ouvertes sont fermées automatiquement par le système")
    fond_ouverture_zero = models.BooleanField(
        'Ouverture avec un fond à 0', default=True,
        help_text="La journée démarre toujours avec un fond de caisse à 0 FCFA")
    alerte_peremption_jours = models.PositiveIntegerField(default=30)
    autoriser_stock_negatif = models.BooleanField(default=True)
    # Annulation de vente : annulation directe par la caissière (sans responsable) pour les petits montants récents
    annulation_libre_montant = models.PositiveIntegerField(
        'Montant max. annulable sans responsable (FCFA)', default=0, help_text='0 = toujours un responsable')
    annulation_libre_delai = models.PositiveIntegerField(
        'Délai max. après la vente (minutes)', default=15, help_text='0 = sans limite de délai')
    annulation_libre_propres_ventes = models.BooleanField(
        'Uniquement ses propres ventes', default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Paramètres'

    def __str__(self):
        return self.nom_enseigne

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class Magasin(TimeStampedModel):
    TYPES = [('supermarche', 'Supermarché'), ('superette', 'Supérette'), ('hypermarche', 'Hypermarché'),
             ('entrepot', 'Entrepôt'), ('point_vente', 'Point de vente')]
    code = models.CharField(max_length=20, unique=True)
    nom = models.CharField(max_length=150)
    type = models.CharField(max_length=20, choices=TYPES, default='supermarche')
    adresse = models.CharField(max_length=255, blank=True)
    ville = models.CharField(max_length=100, blank=True, default='Abidjan')
    commune = models.CharField(max_length=100, blank=True)
    telephone = models.CharField(max_length=50, blank=True)
    email = models.EmailField(blank=True)
    responsable = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='magasins_diriges')
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    heure_ouverture = models.TimeField(null=True, blank=True)
    heure_fermeture = models.TimeField(null=True, blank=True)
    jours_ouverture = models.CharField(max_length=60, blank=True, default='Lundi - Dimanche')
    actif = models.BooleanField(default=True)

    class Meta:
        ordering = ['nom']

    def __str__(self):
        return self.nom


class Taxe(models.Model):
    code = models.CharField(max_length=20, unique=True)
    nom = models.CharField(max_length=100)
    taux = models.DecimalField(max_digits=5, decimal_places=2)
    par_defaut = models.BooleanField(default=False)
    actif = models.BooleanField(default=True)

    class Meta:
        ordering = ['taux']

    def __str__(self):
        return f'{self.nom} ({self.taux}%)'


class Caisse(TimeStampedModel):
    TYPES = [('physique', 'Caisse physique'), ('virtuelle', 'Caisse virtuelle'), ('secours', 'Caisse de secours'),
             ('mobile', 'Caisse mobile')]
    code = models.CharField(max_length=20)
    nom = models.CharField(max_length=100)
    magasin = models.ForeignKey(Magasin, on_delete=models.PROTECT, related_name='caisses')
    type = models.CharField(max_length=20, choices=TYPES, default='physique')
    caissier_attitre = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                         related_name='caisses_attitrees')
    fond_caisse_defaut = models.PositiveIntegerField(default=25000)
    imprimante = models.CharField(max_length=100, blank=True, help_text='Nom / IP imprimante ESC/POS')
    actif = models.BooleanField(default=True)

    class Meta:
        ordering = ['magasin', 'code']
        unique_together = [('magasin', 'code')]

    def __str__(self):
        return f'{self.nom} — {self.magasin}'
