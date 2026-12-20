from django.db import models
from django.db.models import Q, Sum

from apps.core.models import TimeStampedModel


class CompteTresorerie(TimeStampedModel):
    TYPES = [('caisse', 'Caisse (espèces)'), ('banque', 'Compte bancaire'), ('mobile_money', 'Compte Mobile Money marchand')]
    code = models.CharField(max_length=20, unique=True)
    nom = models.CharField(max_length=120)
    type = models.CharField(max_length=15, choices=TYPES)
    magasin = models.ForeignKey('organisation.Magasin', null=True, blank=True, on_delete=models.SET_NULL,
                                related_name='comptes_tresorerie')
    banque = models.CharField(max_length=120, blank=True)
    numero = models.CharField('N° de compte / marchand', max_length=60, blank=True)
    operateur = models.CharField(max_length=20, blank=True, help_text='Code opérateur Mobile Money')
    solde_initial = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    compte_comptable = models.CharField(max_length=10, blank=True)
    actif = models.BooleanField(default=True)

    class Meta:
        ordering = ['type', 'nom']

    def __str__(self):
        return self.nom

    @property
    def solde(self):
        agg = self.mouvements.filter(statut='valide').aggregate(
            e=Sum('montant', filter=Q(type='entree')), s=Sum('montant', filter=Q(type='sortie')))
        return self.solde_initial + (agg['e'] or 0) - (agg['s'] or 0)


class MouvementTresorerie(TimeStampedModel):
    TYPES = [('entree', 'Entrée'), ('sortie', 'Sortie')]
    CATEGORIES = [
        ('recette_ventes', 'Recette des ventes'), ('depot_banque', 'Dépôt en banque'), ('retrait', 'Retrait'),
        ('paiement_fournisseur', 'Paiement fournisseur'), ('depense', 'Dépense'),
        ('reversement_momo', 'Reversement Mobile Money'), ('frais', 'Frais de transaction'),
        ('avance', 'Avance'), ('transfert', 'Transfert interne'), ('remboursement', 'Remboursement client'),
        ('apport', 'Apport / financement'), ('commande_en_ligne', 'Commande en ligne'), ('autre', 'Autre'),
    ]
    STATUTS = [('valide', 'Validé'), ('annule', 'Annulé')]
    reference = models.CharField(max_length=30, unique=True)
    compte = models.ForeignKey(CompteTresorerie, on_delete=models.PROTECT, related_name='mouvements')
    type = models.CharField(max_length=7, choices=TYPES)
    categorie = models.CharField(max_length=25, choices=CATEGORIES, default='autre')
    montant = models.DecimalField(max_digits=16, decimal_places=2)
    date = models.DateField()
    libelle = models.CharField(max_length=255)
    tiers = models.CharField(max_length=150, blank=True)
    reference_source = models.CharField(max_length=60, blank=True, db_index=True,
                                        help_text='Clôture, règlement, reversement… (évite la double saisie)')
    session_caisse = models.ForeignKey('ventes.SessionCaisse', null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name='mouvements_tresorerie')
    mouvement_lie = models.OneToOneField('self', null=True, blank=True, on_delete=models.SET_NULL,
                                         related_name='contrepartie')
    justificatif = models.FileField(upload_to='tresorerie/', null=True, blank=True)
    statut = models.CharField(max_length=8, choices=STATUTS, default='valide')
    rapproche = models.BooleanField(default=False)
    date_rapprochement = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ['-date', '-id']

    def __str__(self):
        return f'{self.reference} {self.libelle}'


class Depense(TimeStampedModel):
    CATEGORIES = [('loyer', 'Loyer'), ('electricite', 'Électricité / eau'), ('salaires', 'Salaires'),
                  ('transport', 'Transport'), ('entretien', 'Entretien & réparations'), ('fournitures', 'Fournitures'),
                  ('marketing', 'Marketing'), ('impots', 'Impôts & taxes'), ('telecom', 'Télécom & internet'),
                  ('securite', 'Sécurité'), ('autre', 'Autre')]
    STATUTS = [('brouillon', 'À valider'), ('validee', 'Validée'), ('payee', 'Payée'), ('rejetee', 'Rejetée')]
    reference = models.CharField(max_length=30, unique=True)
    magasin = models.ForeignKey('organisation.Magasin', null=True, blank=True, on_delete=models.SET_NULL)
    categorie = models.CharField(max_length=15, choices=CATEGORIES, default='autre')
    libelle = models.CharField(max_length=255)
    montant = models.DecimalField(max_digits=14, decimal_places=2)
    date = models.DateField()
    beneficiaire = models.CharField(max_length=150, blank=True)
    compte = models.ForeignKey(CompteTresorerie, null=True, blank=True, on_delete=models.SET_NULL)
    justificatif = models.FileField(upload_to='depenses/', null=True, blank=True)
    statut = models.CharField(max_length=10, choices=STATUTS, default='brouillon')
    approuvee_par = models.ForeignKey('accounts.User', null=True, blank=True, on_delete=models.SET_NULL,
                                      related_name='+')
    mouvement = models.OneToOneField(MouvementTresorerie, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='depense')

    class Meta:
        ordering = ['-date', '-id']

    def __str__(self):
        return f'{self.reference} {self.libelle}'
