from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedModel


class Emplacement(models.Model):
    """Cartographie du magasin / de l'entrepôt : zone > allée > étagère."""
    TYPES = [('rayon', 'Rayon'), ('reserve', 'Réserve'), ('entrepot', 'Entrepôt'), ('chambre_froide', 'Chambre froide'),
             ('quai', 'Quai de réception')]
    magasin = models.ForeignKey('organisation.Magasin', on_delete=models.CASCADE, related_name='emplacements')
    code = models.CharField(max_length=30)
    libelle = models.CharField(max_length=120)
    type = models.CharField(max_length=15, choices=TYPES, default='rayon')
    zone = models.CharField(max_length=60, blank=True)
    capacite = models.PositiveIntegerField(null=True, blank=True)
    actif = models.BooleanField(default=True)

    class Meta:
        ordering = ['magasin', 'code']
        unique_together = [('magasin', 'code')]

    def __str__(self):
        return f'{self.code} — {self.libelle}'


class Transporteur(models.Model):
    nom = models.CharField(max_length=150)
    type = models.CharField(max_length=15, choices=[('interne', 'Flotte interne'), ('externe', 'Prestataire'),
                                                    ('coursier', 'Coursier / moto')], default='interne')
    telephone = models.CharField(max_length=30, blank=True)
    immatriculation = models.CharField(max_length=30, blank=True)
    chauffeur = models.CharField(max_length=120, blank=True)
    actif = models.BooleanField(default=True)

    class Meta:
        ordering = ['nom']

    def __str__(self):
        return self.nom


class Livraison(TimeStampedModel):
    TYPES = [('client', 'Livraison client'), ('transfert', 'Transfert inter-magasins'),
             ('approvisionnement', 'Approvisionnement fournisseur')]
    STATUTS = [('planifiee', 'Planifiée'), ('en_cours', 'En cours'), ('livree', 'Livrée'), ('echec', 'Échec'),
               ('annulee', 'Annulée')]
    reference = models.CharField(max_length=30, unique=True)
    type = models.CharField(max_length=20, choices=TYPES, default='client')
    magasin = models.ForeignKey('organisation.Magasin', on_delete=models.PROTECT, related_name='livraisons')
    transporteur = models.ForeignKey(Transporteur, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='livraisons')
    commande = models.ForeignKey('ecommerce.CommandeClient', null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name='livraisons')
    transfert = models.ForeignKey('stocks.Transfert', null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name='livraisons')
    destinataire = models.CharField(max_length=150)
    telephone = models.CharField(max_length=30, blank=True)
    adresse = models.CharField(max_length=255)
    date_prevue = models.DateTimeField()
    date_livraison = models.DateTimeField(null=True, blank=True)
    statut = models.CharField(max_length=10, choices=STATUTS, default='planifiee', db_index=True)
    cout = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    observations = models.TextField(blank=True)

    class Meta:
        ordering = ['-date_prevue']

    def __str__(self):
        return self.reference


class Perte(TimeStampedModel):
    """Casse, vol, détérioration, péremption : sortie de stock à la validation uniquement."""
    MOTIFS = [('casse', 'Casse'), ('vol', 'Vol / démarque inconnue'), ('peremption', 'Produit périmé'),
              ('deterioration', 'Détérioration'), ('chaine_froid', 'Rupture chaîne du froid'), ('autre', 'Autre')]
    STATUTS = [('declaree', 'Déclarée'), ('validee', 'Validée'), ('rejetee', 'Rejetée')]
    reference = models.CharField(max_length=30, unique=True)
    magasin = models.ForeignKey('organisation.Magasin', on_delete=models.PROTECT, related_name='pertes')
    produit = models.ForeignKey('catalogue.Produit', on_delete=models.PROTECT, related_name='pertes')
    lot = models.ForeignKey('stocks.Lot', null=True, blank=True, on_delete=models.SET_NULL)
    quantite = models.DecimalField(max_digits=12, decimal_places=3)
    cout_unitaire = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    motif = models.CharField(max_length=15, choices=MOTIFS, default='casse')
    description = models.CharField(max_length=255, blank=True)
    photo = models.ImageField(upload_to='pertes/', null=True, blank=True)
    statut = models.CharField(max_length=10, choices=STATUTS, default='declaree', db_index=True)
    valide_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    valide_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def valeur(self):
        return self.quantite * self.cout_unitaire


class RetourFournisseur(TimeStampedModel):
    STATUTS = [('brouillon', 'Brouillon'), ('valide', 'Validé (stock sorti)'), ('avoir_recu', 'Avoir reçu'),
               ('annule', 'Annulé')]
    reference = models.CharField(max_length=30, unique=True)
    fournisseur = models.ForeignKey('achats.Fournisseur', on_delete=models.PROTECT, related_name='retours')
    magasin = models.ForeignKey('organisation.Magasin', on_delete=models.PROTECT, related_name='retours_fournisseurs')
    reception = models.ForeignKey('achats.Reception', null=True, blank=True, on_delete=models.SET_NULL)
    motif = models.CharField(max_length=255)
    statut = models.CharField(max_length=12, choices=STATUTS, default='brouillon')
    montant_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    numero_avoir = models.CharField(max_length=60, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.reference


class LigneRetourFournisseur(models.Model):
    retour = models.ForeignKey(RetourFournisseur, on_delete=models.CASCADE, related_name='lignes')
    produit = models.ForeignKey('catalogue.Produit', on_delete=models.PROTECT)
    lot = models.ForeignKey('stocks.Lot', null=True, blank=True, on_delete=models.SET_NULL)
    quantite = models.DecimalField(max_digits=12, decimal_places=3)
    prix_unitaire = models.DecimalField(max_digits=14, decimal_places=2, default=0)
