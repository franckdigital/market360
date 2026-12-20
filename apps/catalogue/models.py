from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedModel


class Categorie(models.Model):
    nom = models.CharField(max_length=120)
    code = models.CharField(max_length=20, blank=True)
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE, related_name='enfants')
    couleur = models.CharField(max_length=9, default='#10b981')
    icone = models.CharField(max_length=40, blank=True, default='Package')
    ordre = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['ordre', 'nom']
        verbose_name_plural = 'Catégories'

    def __str__(self):
        return f'{self.parent.nom} › {self.nom}' if self.parent_id else self.nom


class Marque(models.Model):
    nom = models.CharField(max_length=120, unique=True)

    class Meta:
        ordering = ['nom']

    def __str__(self):
        return self.nom


class Unite(models.Model):
    code = models.CharField(max_length=10, unique=True)
    nom = models.CharField(max_length=50)
    decimale = models.BooleanField(default=False, help_text='Quantité fractionnable (kg, litre…)')

    def __str__(self):
        return self.code


class Produit(TimeStampedModel):
    code = models.CharField('Code interne', max_length=30, unique=True)
    designation = models.CharField(max_length=200, db_index=True)
    categorie = models.ForeignKey(Categorie, null=True, blank=True, on_delete=models.SET_NULL, related_name='produits')
    marque = models.ForeignKey(Marque, null=True, blank=True, on_delete=models.SET_NULL, related_name='produits')
    description = models.TextField(blank=True)
    photo = models.ImageField(upload_to='produits/', null=True, blank=True)
    unite = models.ForeignKey(Unite, null=True, blank=True, on_delete=models.SET_NULL)
    prix_achat = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    prix_vente = models.DecimalField('Prix de vente TTC', max_digits=14, decimal_places=2, default=0)
    taxe = models.ForeignKey('organisation.Taxe', null=True, blank=True, on_delete=models.SET_NULL)
    stock_min = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    stock_max = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    fournisseur_principal = models.ForeignKey('achats.Fournisseur', null=True, blank=True, on_delete=models.SET_NULL,
                                              related_name='produits')
    emplacement = models.CharField(max_length=60, blank=True, help_text='Rayon / allée / étagère')
    gere_peremption = models.BooleanField(default=False)
    gere_lots = models.BooleanField(default=False)
    vendu_au_poids = models.BooleanField(default=False)
    visible_en_ligne = models.BooleanField(default=True)
    actif = models.BooleanField(default=True)

    class Meta:
        ordering = ['designation']

    def __str__(self):
        return self.designation

    @property
    def taux_tva(self):
        return self.taxe.taux if self.taxe_id else 0

    @property
    def code_barre_principal(self):
        cb = next((c for c in self.codes_barres.all() if c.principal), None)
        cb = cb or next(iter(self.codes_barres.all()), None)
        return cb.code if cb else None

    def save(self, *args, **kwargs):
        if self.pk:
            old = Produit.objects.filter(pk=self.pk).values('prix_achat', 'prix_vente').first()
            if old and (old['prix_achat'] != self.prix_achat or old['prix_vente'] != self.prix_vente):
                from apps.core.middleware import get_current_request
                req = get_current_request()
                user = req.user if req and req.user.is_authenticated else None
                super().save(*args, **kwargs)
                HistoriquePrix.objects.create(
                    produit=self, ancien_prix_achat=old['prix_achat'], nouveau_prix_achat=self.prix_achat,
                    ancien_prix_vente=old['prix_vente'], nouveau_prix_vente=self.prix_vente, user=user,
                    motif=getattr(self, '_motif_prix', '') or '')
                return
        super().save(*args, **kwargs)


class CodeBarre(models.Model):
    TYPES = [('EAN13', 'EAN-13'), ('EAN8', 'EAN-8'), ('UPC', 'UPC-A'), ('CODE128', 'Code 128'),
             ('QR', 'QR code'), ('INTERNE', 'Interne')]
    produit = models.ForeignKey(Produit, on_delete=models.CASCADE, related_name='codes_barres')
    code = models.CharField(max_length=64, unique=True)
    type = models.CharField(max_length=10, choices=TYPES, default='EAN13')
    principal = models.BooleanField(default=False)
    quantite = models.DecimalField('Quantité par scan', max_digits=10, decimal_places=3, default=1,
                                   help_text='Ex. 12 pour un carton de 12')
    libelle = models.CharField(max_length=80, blank=True)

    class Meta:
        ordering = ['-principal', 'id']

    def __str__(self):
        return self.code


class PrixMagasin(models.Model):
    """Prix de vente spécifique à un magasin (Lot 8)."""
    produit = models.ForeignKey(Produit, on_delete=models.CASCADE, related_name='prix_magasins')
    magasin = models.ForeignKey('organisation.Magasin', on_delete=models.CASCADE, related_name='prix_produits')
    prix_vente = models.DecimalField(max_digits=14, decimal_places=2)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [('produit', 'magasin')]


class HistoriquePrix(models.Model):
    produit = models.ForeignKey(Produit, on_delete=models.CASCADE, related_name='historique_prix')
    magasin = models.ForeignKey('organisation.Magasin', null=True, blank=True, on_delete=models.SET_NULL)
    ancien_prix_achat = models.DecimalField(max_digits=14, decimal_places=2, null=True)
    nouveau_prix_achat = models.DecimalField(max_digits=14, decimal_places=2, null=True)
    ancien_prix_vente = models.DecimalField(max_digits=14, decimal_places=2, null=True)
    nouveau_prix_vente = models.DecimalField(max_digits=14, decimal_places=2, null=True)
    motif = models.CharField(max_length=200, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
