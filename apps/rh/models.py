from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedModel


class Employe(TimeStampedModel):
    CONTRATS = [('cdi', 'CDI'), ('cdd', 'CDD'), ('stage', 'Stage'), ('journalier', 'Journalier'),
                ('prestataire', 'Prestataire')]
    STATUTS = [('actif', 'Actif'), ('conge', 'En congé'), ('suspendu', 'Suspendu'), ('sorti', 'Sorti')]
    matricule = models.CharField(max_length=20, unique=True)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name='employe')
    nom = models.CharField(max_length=100)
    prenoms = models.CharField(max_length=150)
    sexe = models.CharField(max_length=1, choices=[('M', 'Masculin'), ('F', 'Féminin')], blank=True)
    date_naissance = models.DateField(null=True, blank=True)
    telephone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    adresse = models.CharField(max_length=255, blank=True)
    numero_cnps = models.CharField('N° CNPS', max_length=30, blank=True)
    poste = models.CharField(max_length=100)
    magasin = models.ForeignKey('organisation.Magasin', null=True, blank=True, on_delete=models.SET_NULL,
                                related_name='employes')
    type_contrat = models.CharField(max_length=12, choices=CONTRATS, default='cdi')
    date_embauche = models.DateField(null=True, blank=True)
    date_fin_contrat = models.DateField(null=True, blank=True)
    salaire_base = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    statut = models.CharField(max_length=10, choices=STATUTS, default='actif')
    photo = models.ImageField(upload_to='employes/', null=True, blank=True)
    contrat = models.FileField(upload_to='employes/contrats/', null=True, blank=True)
    solde_conges = models.DecimalField(max_digits=5, decimal_places=1, default=26)

    class Meta:
        ordering = ['nom', 'prenoms']

    def __str__(self):
        return f'{self.prenoms} {self.nom}'


class Planning(models.Model):
    employe = models.ForeignKey(Employe, on_delete=models.CASCADE, related_name='plannings')
    date = models.DateField(db_index=True)
    heure_debut = models.TimeField()
    heure_fin = models.TimeField()
    poste = models.CharField(max_length=100, blank=True, help_text='Ex. Caisse 02, Rayon frais…')
    caisse = models.ForeignKey('organisation.Caisse', null=True, blank=True, on_delete=models.SET_NULL)
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ['date', 'heure_debut']


class Presence(models.Model):
    STATUTS = [('present', 'Présent'), ('retard', 'En retard'), ('absent', 'Absent'), ('absence_justifiee', 'Absence justifiée'),
               ('conge', 'En congé')]
    employe = models.ForeignKey(Employe, on_delete=models.CASCADE, related_name='presences')
    date = models.DateField(db_index=True)
    heure_arrivee = models.TimeField(null=True, blank=True)
    heure_depart = models.TimeField(null=True, blank=True)
    statut = models.CharField(max_length=20, choices=STATUTS, default='present')
    justification = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ['-date']
        unique_together = [('employe', 'date')]


class Conge(TimeStampedModel):
    TYPES = [('annuel', 'Congé annuel'), ('maladie', 'Congé maladie'), ('maternite', 'Congé maternité'),
             ('paternite', 'Congé paternité'), ('sans_solde', 'Sans solde'), ('exceptionnel', 'Permission exceptionnelle')]
    STATUTS = [('demande', 'Demandé'), ('approuve', 'Approuvé'), ('rejete', 'Rejeté'), ('annule', 'Annulé')]
    employe = models.ForeignKey(Employe, on_delete=models.CASCADE, related_name='conges')
    type = models.CharField(max_length=15, choices=TYPES, default='annuel')
    date_debut = models.DateField()
    date_fin = models.DateField()
    motif = models.CharField(max_length=255, blank=True)
    statut = models.CharField(max_length=10, choices=STATUTS, default='demande')
    approuve_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='+')

    class Meta:
        ordering = ['-date_debut']

    @property
    def nb_jours(self):
        return (self.date_fin - self.date_debut).days + 1


class Prime(TimeStampedModel):
    TYPES = [('prime', 'Prime'), ('commission', 'Commission sur ventes'), ('bonus', 'Bonus objectif'),
             ('retenue', 'Retenue')]
    STATUTS = [('proposee', 'Proposée'), ('validee', 'Validée'), ('payee', 'Payée')]
    employe = models.ForeignKey(Employe, on_delete=models.CASCADE, related_name='primes')
    type = models.CharField(max_length=12, choices=TYPES, default='prime')
    montant = models.DecimalField(max_digits=12, decimal_places=2)
    periode = models.CharField(max_length=7, help_text='AAAA-MM')
    motif = models.CharField(max_length=255, blank=True)
    statut = models.CharField(max_length=10, choices=STATUTS, default='proposee')

    class Meta:
        ordering = ['-periode']
