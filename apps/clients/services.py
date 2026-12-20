from django.db import transaction
from django.db.models import F

from apps.core.exceptions import BusinessError

from .models import Client, MouvementPoints


@transaction.atomic
def mouvement_points(client, points, type_mvt, description='', vente=None):
    client = Client.objects.select_for_update().get(pk=client.pk)
    if client.points + points < 0:
        raise BusinessError(f'Points insuffisants (solde : {client.points}).')
    client.points += points
    client.save(update_fields=['points'])
    return MouvementPoints.objects.create(client=client, type=type_mvt, points=points, solde_apres=client.points,
                                          vente=vente, description=description[:255])


def points_pour_montant(montant):
    from apps.organisation.models import Parametres
    p = Parametres.get()
    if not p.fidelite_active or p.fidelite_tranche <= 0:
        return 0
    return int(montant // p.fidelite_tranche)


def valeur_points(points):
    from apps.organisation.models import Parametres
    return points * Parametres.get().fidelite_valeur_point
