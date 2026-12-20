from django.db import models

from apps.core.models import TimeStampedModel


class CompteComptable(models.Model):
    numero = models.CharField(max_length=12, unique=True)
    intitule = models.CharField(max_length=200)
    classe = models.PositiveSmallIntegerField()
    actif = models.BooleanField(default=True)

    class Meta:
        ordering = ['numero']

    def __str__(self):
        return f'{self.numero} — {self.intitule}'

    def save(self, *args, **kwargs):
        self.classe = int(str(self.numero)[0])
        super().save(*args, **kwargs)


class Journal(models.Model):
    TYPES = [('ventes', 'Ventes'), ('achats', 'Achats'), ('caisse', 'Caisse'), ('banque', 'Banque'),
             ('mobile_money', 'Mobile Money'), ('od', 'Opérations diverses')]
    code = models.CharField(max_length=6, unique=True)
    intitule = models.CharField(max_length=100)
    type = models.CharField(max_length=15, choices=TYPES)

    class Meta:
        ordering = ['code']
        verbose_name_plural = 'Journaux'

    def __str__(self):
        return f'{self.code} — {self.intitule}'


class Exercice(models.Model):
    libelle = models.CharField(max_length=50)
    date_debut = models.DateField()
    date_fin = models.DateField()
    cloture = models.BooleanField(default=False)

    class Meta:
        ordering = ['-date_debut']

    def __str__(self):
        return self.libelle


class Ecriture(TimeStampedModel):
    STATUTS = [('brouillard', 'Brouillard'), ('validee', 'Validée')]
    numero = models.CharField(max_length=30, unique=True)
    journal = models.ForeignKey(Journal, on_delete=models.PROTECT, related_name='ecritures')
    date = models.DateField(db_index=True)
    libelle = models.CharField(max_length=255)
    piece = models.CharField(max_length=60, blank=True)
    source_type = models.CharField(max_length=40, null=True, blank=True)
    source_id = models.CharField(max_length=40, null=True, blank=True)
    magasin = models.ForeignKey('organisation.Magasin', null=True, blank=True, on_delete=models.SET_NULL)
    statut = models.CharField(max_length=10, choices=STATUTS, default='validee')
    automatique = models.BooleanField(default=True)

    class Meta:
        ordering = ['-date', '-id']
        # Une pièce source ne génère qu'une écriture (protection contre la double comptabilisation)
        unique_together = [('source_type', 'source_id')]

    def __str__(self):
        return f'{self.numero} {self.libelle}'

    @property
    def total_debit(self):
        return sum((l.debit for l in self.lignes.all()), 0)

    @property
    def total_credit(self):
        return sum((l.credit for l in self.lignes.all()), 0)


class LigneEcriture(models.Model):
    ecriture = models.ForeignKey(Ecriture, on_delete=models.CASCADE, related_name='lignes')
    compte = models.ForeignKey(CompteComptable, on_delete=models.PROTECT, related_name='lignes')
    libelle = models.CharField(max_length=255, blank=True)
    debit = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    credit = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    tiers = models.CharField(max_length=150, blank=True)

    class Meta:
        ordering = ['id']
