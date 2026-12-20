from django.conf import settings
from django.db import models
from django.db.models import Sum

from apps.core.models import TimeStampedModel


class Fournisseur(TimeStampedModel):
    code = models.CharField(max_length=20, unique=True)
    raison_sociale = models.CharField(max_length=200)
    ncc = models.CharField('N° compte contribuable', max_length=50, blank=True)
    rccm = models.CharField(max_length=50, blank=True)
    contact_nom = models.CharField(max_length=120, blank=True)
    telephone = models.CharField(max_length=50, blank=True)
    email = models.EmailField(blank=True)
    adresse = models.CharField(max_length=255, blank=True)
    ville = models.CharField(max_length=100, blank=True)
    conditions_paiement = models.CharField(max_length=120, blank=True, default='30 jours fin de mois')
    delai_paiement_jours = models.PositiveIntegerField(default=30)
    delai_livraison_jours = models.PositiveIntegerField(default=3)
    actif = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ['raison_sociale']

    def __str__(self):
        return self.raison_sociale

    @property
    def solde(self):
        """Montant restant dû au fournisseur."""
        agg = self.factures.exclude(statut='annulee').aggregate(t=Sum('montant_ttc'), p=Sum('montant_paye'))
        return (agg['t'] or 0) - (agg['p'] or 0)


class BonCommande(TimeStampedModel):
    STATUTS = [
        ('brouillon', "Demande d'achat"), ('a_valider', 'En attente de validation'), ('valide', 'Validé'),
        ('envoye', 'Transmis au fournisseur'), ('partiel', 'Livré partiellement'), ('recu', 'Livré'),
        ('annule', 'Annulé'), ('rejete', 'Rejeté'),
    ]
    reference = models.CharField(max_length=30, unique=True)
    fournisseur = models.ForeignKey(Fournisseur, on_delete=models.PROTECT, related_name='commandes')
    magasin = models.ForeignKey('organisation.Magasin', on_delete=models.PROTECT, related_name='commandes')
    statut = models.CharField(max_length=12, choices=STATUTS, default='brouillon')
    date_commande = models.DateField(null=True, blank=True)
    date_livraison_prevue = models.DateField(null=True, blank=True)
    valide_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    date_validation = models.DateTimeField(null=True, blank=True)
    motif_annulation = models.CharField(max_length=255, blank=True)
    observations = models.TextField(blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.reference

    @property
    def montant_ht(self):
        return sum((l.quantite * l.prix_unitaire for l in self.lignes.all()), 0)

    @property
    def taux_reception(self):
        lignes = list(self.lignes.all())
        total = sum((l.quantite for l in lignes), 0)
        recu = sum((min(l.quantite_recue, l.quantite) for l in lignes), 0)
        return round(float(recu / total * 100), 1) if total else 0


class LigneCommande(models.Model):
    commande = models.ForeignKey(BonCommande, on_delete=models.CASCADE, related_name='lignes')
    produit = models.ForeignKey('catalogue.Produit', on_delete=models.PROTECT)
    quantite = models.DecimalField(max_digits=14, decimal_places=3)
    prix_unitaire = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    quantite_recue = models.DecimalField(max_digits=14, decimal_places=3, default=0)

    @property
    def reliquat(self):
        return max(self.quantite - self.quantite_recue, 0)


class Reception(TimeStampedModel):
    STATUTS = [('brouillon', 'En cours'), ('validee', 'Validée'), ('annulee', 'Annulée')]
    reference = models.CharField(max_length=30, unique=True)
    commande = models.ForeignKey(BonCommande, null=True, blank=True, on_delete=models.PROTECT,
                                 related_name='receptions')
    fournisseur = models.ForeignKey(Fournisseur, on_delete=models.PROTECT, related_name='receptions')
    magasin = models.ForeignKey('organisation.Magasin', on_delete=models.PROTECT, related_name='receptions')
    statut = models.CharField(max_length=10, choices=STATUTS, default='brouillon')
    numero_bl = models.CharField('N° bon de livraison', max_length=60, blank=True)
    date_reception = models.DateTimeField(null=True, blank=True)
    valide_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    observations = models.TextField(blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.reference

    @property
    def montant_ht(self):
        return sum(((l.quantite_recue - l.quantite_endommagee) * l.prix_unitaire for l in self.lignes.all()), 0)


class LigneReception(models.Model):
    reception = models.ForeignKey(Reception, on_delete=models.CASCADE, related_name='lignes')
    ligne_commande = models.ForeignKey(LigneCommande, null=True, blank=True, on_delete=models.SET_NULL)
    produit = models.ForeignKey('catalogue.Produit', on_delete=models.PROTECT)
    quantite_commandee = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    quantite_recue = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    quantite_endommagee = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    prix_unitaire = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    numero_lot = models.CharField(max_length=60, blank=True)
    date_peremption = models.DateField(null=True, blank=True)
    observation = models.CharField(max_length=255, blank=True)

    @property
    def ecart(self):
        return self.quantite_recue - self.quantite_commandee

    @property
    def etat(self):
        if self.quantite_commandee == 0:
            return 'supplementaire'
        if self.quantite_recue < self.quantite_commandee:
            return 'manquant'
        if self.quantite_recue > self.quantite_commandee:
            return 'excedent'
        return 'conforme'


class FactureFournisseur(TimeStampedModel):
    STATUTS = [('non_payee', 'Non payée'), ('partielle', 'Partiellement payée'), ('payee', 'Payée'),
               ('annulee', 'Annulée')]
    reference = models.CharField(max_length=30, unique=True)
    numero_fournisseur = models.CharField('N° facture fournisseur', max_length=60, blank=True)
    fournisseur = models.ForeignKey(Fournisseur, on_delete=models.PROTECT, related_name='factures')
    reception = models.ForeignKey(Reception, null=True, blank=True, on_delete=models.SET_NULL, related_name='factures')
    magasin = models.ForeignKey('organisation.Magasin', null=True, blank=True, on_delete=models.SET_NULL)
    date_facture = models.DateField()
    date_echeance = models.DateField(null=True, blank=True)
    montant_ht = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    montant_tva = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    montant_ttc = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    montant_paye = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    statut = models.CharField(max_length=10, choices=STATUTS, default='non_payee')
    justificatif = models.FileField(upload_to='factures/', null=True, blank=True)

    class Meta:
        ordering = ['-date_facture']

    def __str__(self):
        return f'{self.reference} — {self.fournisseur}'

    @property
    def reste_a_payer(self):
        return self.montant_ttc - self.montant_paye


class ReglementFournisseur(TimeStampedModel):
    MODES = [('especes', 'Espèces'), ('virement', 'Virement bancaire'), ('cheque', 'Chèque'),
             ('mobile_money', 'Mobile Money')]
    reference = models.CharField(max_length=30, unique=True)
    facture = models.ForeignKey(FactureFournisseur, on_delete=models.PROTECT, related_name='reglements')
    montant = models.DecimalField(max_digits=14, decimal_places=2)
    date = models.DateField()
    mode = models.CharField(max_length=15, choices=MODES, default='virement')
    compte = models.ForeignKey('tresorerie.CompteTresorerie', on_delete=models.PROTECT, related_name='reglements')
    reference_paiement = models.CharField(max_length=80, blank=True)

    class Meta:
        ordering = ['-date']
