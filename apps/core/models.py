from django.conf import settings
from django.db import models, transaction
from django.utils import timezone


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='+', editable=False,
    )

    class Meta:
        abstract = True


class Sequence(models.Model):
    """Compteur de numérotation (verrouillé en base pour éviter les doublons)."""
    cle = models.CharField(max_length=60, unique=True)
    valeur = models.PositiveBigIntegerField(default=0)

    class Meta:
        verbose_name = 'Séquence'

    def __str__(self):
        return f'{self.cle}={self.valeur}'


def next_reference(prefix, daily=False, width=5):
    """Retourne une référence unique : PREFIX-000123 ou PREFIX-20261213-0001."""
    today = timezone.localdate()
    cle = f'{prefix}-{today:%Y%m%d}' if daily else prefix
    with transaction.atomic():
        seq, _ = Sequence.objects.select_for_update().get_or_create(cle=cle)
        seq.valeur += 1
        seq.save(update_fields=['valeur'])
        n = seq.valeur
    if daily:
        return f'{prefix}-{today:%Y%m%d}-{n:0{max(width - 1, 4)}d}'
    return f'{prefix}-{n:0{width}d}'
