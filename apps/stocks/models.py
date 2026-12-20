from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedModel


class Stock(models.Model):
    produit = models.ForeignKey('catalogue.Produit', on_delete=models.CASCADE, related_name='stocks')
    magasin = models.ForeignKey('organisation.Magasin', on_delete=models.CASCADE, related_name='stocks')
    quantite = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    quantite_reservee = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [('produit', 'magasin')]

    def __str__(self):
        return f'{self.produit} @ {self.magasin}: {self.quantite}'

    @property
    def disponible(self):
        return self.quantite - self.quantite_reservee


class Lot(models.Model):
    STATUTS = [('actif', 'Actif'), ('retire', 'Retiré du rayon'), ('epuise', 'Épuisé'), ('expire', 'Expiré')]
    produit = models.ForeignKey('catalogue.Produit', on_delete=models.CASCADE, related_name='lots')
    magasin = models.ForeignKey('organisation.Magasin', on_delete=models.CASCADE, related_name='lots')
    numero_lot = models.CharField(max_length=60, blank=True)
    date_peremption = models.DateField(null=True, blank=True, db_index=True)
    quantite_initiale = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    quantite_restante = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    reception = models.ForeignKey('achats.Reception', null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name='lots')
    statut = models.CharField(max_length=10, choices=STATUTS, default='actif')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['date_peremption', 'id']

    def __str__(self):
        return f'Lot {self.numero_lot or self.id} — {self.produit}'


class MouvementStock(models.Model):
    TYPES = [
        ('reception', 'Entrée — réception'),
        ('vente', 'Sortie — vente'),
        ('retour_client', 'Entrée — retour client'),
        ('annulation_vente', 'Entrée — annulation de vente'),
        ('transfert_sortie', 'Sortie — transfert'),
        ('transfert_entree', 'Entrée — transfert'),
        ('ajustement_plus', 'Ajustement positif'),
        ('ajustement_moins', 'Ajustement négatif'),
        ('inventaire', "Régularisation d'inventaire"),
        ('perte', 'Sortie — perte / casse'),
        ('peremption', 'Sortie — produit périmé'),
        ('retour_fournisseur', 'Sortie — retour fournisseur'),
        ('commande_en_ligne', 'Sortie — commande en ligne'),
        ('stock_initial', 'Stock initial'),
        ('entree_directe', 'Entrée directe (scan)'),
    ]
    produit = models.ForeignKey('catalogue.Produit', on_delete=models.PROTECT, related_name='mouvements')
    magasin = models.ForeignKey('organisation.Magasin', on_delete=models.PROTECT, related_name='mouvements')
    type = models.CharField(max_length=25, choices=TYPES)
    quantite = models.DecimalField(max_digits=14, decimal_places=3, help_text='Signée : + entrée, - sortie')
    quantite_avant = models.DecimalField(max_digits=14, decimal_places=3)
    quantite_apres = models.DecimalField(max_digits=14, decimal_places=3)
    cout_unitaire = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    lot = models.ForeignKey(Lot, null=True, blank=True, on_delete=models.SET_NULL, related_name='mouvements')
    reference = models.CharField(max_length=60, blank=True, db_index=True)
    motif = models.CharField(max_length=255, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'{self.get_type_display()} {self.quantite} {self.produit}'


class Transfert(TimeStampedModel):
    STATUTS = [('brouillon', 'Brouillon'), ('expedie', 'Expédié'), ('recu', 'Reçu'), ('annule', 'Annulé')]
    reference = models.CharField(max_length=30, unique=True)
    magasin_source = models.ForeignKey('organisation.Magasin', on_delete=models.PROTECT, related_name='transferts_sortants')
    magasin_destination = models.ForeignKey('organisation.Magasin', on_delete=models.PROTECT,
                                            related_name='transferts_entrants')
    statut = models.CharField(max_length=10, choices=STATUTS, default='brouillon')
    date_expedition = models.DateTimeField(null=True, blank=True)
    date_reception = models.DateTimeField(null=True, blank=True)
    recu_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name='+')
    observations = models.TextField(blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.reference


class LigneTransfert(models.Model):
    transfert = models.ForeignKey(Transfert, on_delete=models.CASCADE, related_name='lignes')
    produit = models.ForeignKey('catalogue.Produit', on_delete=models.PROTECT)
    quantite = models.DecimalField(max_digits=14, decimal_places=3)
    quantite_recue = models.DecimalField(max_digits=14, decimal_places=3, null=True, blank=True)


class Inventaire(TimeStampedModel):
    STATUTS = [('en_cours', 'En cours de comptage'), ('a_valider', 'À valider'), ('valide', 'Validé'),
               ('annule', 'Annulé')]
    reference = models.CharField(max_length=30, unique=True)
    magasin = models.ForeignKey('organisation.Magasin', on_delete=models.PROTECT, related_name='inventaires')
    zone = models.CharField(max_length=100, blank=True, help_text='Zone / rayon inventorié')
    categorie = models.ForeignKey('catalogue.Categorie', null=True, blank=True, on_delete=models.SET_NULL)
    statut = models.CharField(max_length=10, choices=STATUTS, default='en_cours')
    valide_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    date_validation = models.DateTimeField(null=True, blank=True)
    observations = models.TextField(blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.reference


class LigneInventaire(models.Model):
    inventaire = models.ForeignKey(Inventaire, on_delete=models.CASCADE, related_name='lignes')
    produit = models.ForeignKey('catalogue.Produit', on_delete=models.PROTECT)
    stock_theorique = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    quantite_comptee = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    cout_unitaire = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    compte_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [('inventaire', 'produit')]
        ordering = ['-updated_at']

    @property
    def ecart(self):
        return self.quantite_comptee - self.stock_theorique

    @property
    def valeur_ecart(self):
        return self.ecart * self.cout_unitaire
