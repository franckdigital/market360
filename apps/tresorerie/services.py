from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import BusinessError
from apps.core.models import next_reference
from apps.core.utils import dec

from .models import CompteTresorerie, MouvementTresorerie


def enregistrer_mouvement(compte, type_mvt, categorie, montant, libelle, user=None, date=None, tiers='',
                          reference_source='', session=None, mouvement_lie=None, justificatif=None):
    montant = dec(montant)
    if montant <= 0:
        raise BusinessError('Le montant doit être positif.')
    return MouvementTresorerie.objects.create(
        reference=next_reference('MT', daily=True), compte=compte, type=type_mvt, categorie=categorie,
        montant=montant, date=date or timezone.localdate(), libelle=libelle[:255], tiers=tiers[:150],
        reference_source=reference_source, session_caisse=session, mouvement_lie=mouvement_lie,
        justificatif=justificatif, created_by=user)


@transaction.atomic
def transfert_fonds(source, destination, montant, libelle, user=None, categorie='transfert', frais=0, date=None,
                    reference_source=''):
    """Transfert entre deux comptes (dépôt banque, retrait, reversement Mobile Money…)."""
    if source == destination:
        raise BusinessError('Comptes source et destination identiques.')
    montant, frais = dec(montant), dec(frais)
    sortie = enregistrer_mouvement(source, 'sortie', categorie, montant, libelle, user, date,
                                   tiers=destination.nom, reference_source=reference_source)
    net = montant - frais
    entree = enregistrer_mouvement(destination, 'entree', categorie, net, libelle, user, date, tiers=source.nom,
                                   reference_source=reference_source, mouvement_lie=sortie)
    # Les frais (montant - net) sont une charge : constatés en comptabilité (compte 631), pas en trésorerie.
    return sortie, entree


def compte_par_defaut(type_compte, magasin_id=None, operateur=None):
    qs = CompteTresorerie.objects.filter(type=type_compte, actif=True)
    if operateur:
        qs = qs.filter(operateur=operateur)
    if magasin_id:
        c = qs.filter(magasin_id=magasin_id).first()
        if c:
            return c
    return qs.filter(magasin__isnull=True).first() or qs.first()
