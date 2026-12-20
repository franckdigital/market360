from django.db import models

from apps.core.models import TimeStampedModel


class Promotion(TimeStampedModel):
    TYPES = [
        ('pourcentage', 'Réduction en pourcentage'),
        ('montant_fixe', 'Réduction en valeur fixe'),
        ('prix_special', 'Prix spécial'),
        ('x_achetes_y_offerts', 'X achetés, Y offerts'),
        ('quantite', 'Promotion par quantité (palier)'),
    ]
    PORTEES = [('produits', 'Produits sélectionnés'), ('categories', 'Catégories'), ('tous', 'Tous les produits')]
    CIBLES = [('tous', 'Tous les clients'), ('fideles', 'Clients fidélité'), ('niveau', 'Niveau de fidélité minimum')]
    NIVEAUX = [('bronze', 'Bronze'), ('argent', 'Argent'), ('or', 'Or'), ('platine', 'Platine')]

    code = models.CharField(max_length=30, unique=True)
    nom = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    type = models.CharField(max_length=25, choices=TYPES, default='pourcentage')
    valeur = models.DecimalField(max_digits=14, decimal_places=2, default=0,
                                 help_text='% ou montant ou prix spécial selon le type')
    quantite_achetee = models.PositiveIntegerField(default=2, help_text='X (pour X achetés Y offerts)')
    quantite_offerte = models.PositiveIntegerField(default=1, help_text='Y (pour X achetés Y offerts)')
    quantite_min = models.DecimalField(max_digits=10, decimal_places=3, default=1)
    portee = models.CharField(max_length=15, choices=PORTEES, default='produits')
    produits = models.ManyToManyField('catalogue.Produit', blank=True, related_name='promotions')
    categories = models.ManyToManyField('catalogue.Categorie', blank=True, related_name='promotions')
    magasins = models.ManyToManyField('organisation.Magasin', blank=True, related_name='promotions',
                                      help_text='Vide = tous les magasins')
    date_debut = models.DateField()
    date_fin = models.DateField()
    heure_debut = models.TimeField(null=True, blank=True)
    heure_fin = models.TimeField(null=True, blank=True)
    jours = models.JSONField(default=list, blank=True, help_text='Jours de la semaine (0=lundi). Vide = tous')
    cible = models.CharField(max_length=10, choices=CIBLES, default='tous')
    niveau_min = models.CharField(max_length=10, choices=NIVEAUX, blank=True)
    priorite = models.PositiveSmallIntegerField(default=0)
    actif = models.BooleanField(default=True)

    class Meta:
        ordering = ['-date_debut']

    def __str__(self):
        return self.nom

    @property
    def statut(self):
        from django.utils import timezone
        today = timezone.localdate()
        if not self.actif:
            return 'inactive'
        if today < self.date_debut:
            return 'programmee'
        if today > self.date_fin:
            return 'terminee'
        return 'en_cours'
