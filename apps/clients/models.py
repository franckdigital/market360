import secrets

from django.db import models

from apps.core.models import TimeStampedModel


class Client(TimeStampedModel):
    NIVEAUX = [('bronze', 'Bronze'), ('argent', 'Argent'), ('or', 'Or'), ('platine', 'Platine')]
    code = models.CharField(max_length=20, unique=True)
    carte_fidelite = models.CharField(max_length=40, unique=True, help_text='Code QR de la carte numérique')
    nom = models.CharField(max_length=100)
    prenoms = models.CharField(max_length=150, blank=True)
    telephone = models.CharField(max_length=30, unique=True)
    email = models.EmailField(blank=True)
    adresse = models.CharField(max_length=255, blank=True)
    date_naissance = models.DateField(null=True, blank=True)
    preferences = models.TextField(blank=True)
    points = models.IntegerField(default=0)
    niveau = models.CharField(max_length=10, choices=NIVEAUX, default='bronze')
    total_achats = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    nb_visites = models.PositiveIntegerField(default=0)
    derniere_visite = models.DateTimeField(null=True, blank=True)
    accepte_notifications = models.BooleanField(default=True)
    magasin_inscription = models.ForeignKey('organisation.Magasin', null=True, blank=True, on_delete=models.SET_NULL)
    actif = models.BooleanField(default=True)

    class Meta:
        ordering = ['nom', 'prenoms']

    def __str__(self):
        return f'{self.nom} {self.prenoms}'.strip()

    def save(self, *args, **kwargs):
        if not self.code:
            from apps.core.models import next_reference
            self.code = next_reference('CLI', width=6)
        if not self.carte_fidelite:
            self.carte_fidelite = 'M360-' + secrets.token_hex(5).upper()
        super().save(*args, **kwargs)

    def recalculer_niveau(self):
        from apps.organisation.models import Parametres
        p = Parametres.get()
        t = self.total_achats
        self.niveau = ('platine' if t >= p.seuil_platine else 'or' if t >= p.seuil_or
                       else 'argent' if t >= p.seuil_argent else 'bronze')


class MouvementPoints(models.Model):
    TYPES = [('gain', 'Gain'), ('utilisation', 'Utilisation'), ('ajustement', 'Ajustement'),
             ('annulation', 'Annulation'), ('expiration', 'Expiration')]
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='mouvements_points')
    type = models.CharField(max_length=12, choices=TYPES)
    points = models.IntegerField()
    solde_apres = models.IntegerField(default=0)
    vente = models.ForeignKey('ventes.Vente', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    description = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
