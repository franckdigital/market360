import uuid
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.audit import log_action
from apps.core.exceptions import BusinessError
from apps.core.utils import dec, money

from .models import TransactionMobileMoney
from .providers import ProviderError, get_provider


def nouvelle_reference():
    return 'MM' + timezone.localtime().strftime('%y%m%d') + uuid.uuid4().hex[:10].upper()


def initier_transaction(operateur, montant, telephone='', vente=None, commande=None, magasin=None, user=None):
    if not operateur.actif:
        raise BusinessError(f'{operateur.nom} est désactivé.')
    tx = TransactionMobileMoney.objects.create(
        reference=nouvelle_reference(), operateur=operateur, montant=money(montant), telephone=telephone or '',
        vente=vente, commande=commande, magasin=magasin, created_by=user,
        frais=money(dec(montant) * operateur.frais_pourcentage / 100),
        expire_at=timezone.now() + timedelta(minutes=settings.MARKET360['MOMO_TRANSACTION_TIMEOUT_MIN']))
    try:
        res = get_provider(operateur).initiate(tx)
    except (ProviderError, Exception) as exc:  # noqa — l'opérateur ne doit pas bloquer la caisse
        tx.message_erreur = str(exc)[:255]
        tx.instructions = ("Intégration indisponible : paiement sur numéro marchand puis validation manuelle "
                           "par un responsable (référence opérateur obligatoire).")
        tx.save(update_fields=['message_erreur', 'instructions'])
        log_action('erreur_operateur', 'paiements', tx, niveau='warning', details={'erreur': str(exc)[:200]})
        return tx
    tx.qr_payload = res.get('qr_payload', '')
    tx.url_paiement = res.get('url_paiement', '')
    tx.instructions = res.get('instructions', '')[:255]
    tx.payload_initiation = res.get('payload', {})
    tx.save()
    return tx


def confirmer_transaction(tx, reference_operateur, mode, payload=None, user=None, motif='', montant_recu=None):
    """
    Confirme une transaction (idempotent) puis finalise la vente/commande rattachée.
    La référence opérateur est unique : un même paiement ne peut jamais être utilisé deux fois.
    """
    with transaction.atomic():
        tx = TransactionMobileMoney.objects.select_for_update().get(pk=tx.pk)
        if tx.statut == 'confirmee':
            return tx
        if tx.statut not in ('en_attente', 'expiree'):
            raise BusinessError(f'Transaction au statut « {tx.get_statut_display()} » : confirmation impossible.')
        ref = (reference_operateur or '').strip() or None
        if mode == 'manuelle' and not ref:
            raise BusinessError("La référence de transaction opérateur est obligatoire pour une validation manuelle.")
        if ref and TransactionMobileMoney.objects.filter(reference_operateur=ref).exclude(pk=tx.pk).exists():
            log_action('double_utilisation_paiement', 'paiements', tx, niveau='critique',
                       details={'reference_operateur': ref})
            raise BusinessError('Cette référence opérateur a déjà été utilisée pour un autre paiement.',
                                code='paiement_deja_utilise')
        if montant_recu is not None and money(montant_recu) < tx.montant:
            tx.statut = 'echouee'
            tx.message_erreur = f'Montant reçu {montant_recu} inférieur au montant attendu {tx.montant}'
            tx.save()
            log_action('paiement_montant_incorrect', 'paiements', tx, niveau='critique')
            raise BusinessError('Montant confirmé par l’opérateur inférieur au montant dû.')
        tx.statut = 'confirmee'
        tx.reference_operateur = ref or f'SBX-{tx.reference}'
        tx.mode_confirmation = mode
        tx.payload_confirmation = payload or {}
        tx.confirmee_at = timezone.now()
        tx.valide_par = user
        tx.motif_validation = motif[:255]
        tx.save()
    log_action('confirmation_paiement', 'paiements', tx, niveau='critique' if mode == 'manuelle' else 'info',
               details={'mode': mode, 'reference_operateur': tx.reference_operateur, 'motif': motif}, user=user)
    _propager(tx)
    return tx


def _propager(tx):
    if tx.vente_id:
        from apps.ventes.services import paiement_confirme
        paiement_confirme(tx)
    if tx.commande_id:
        from apps.ecommerce.services import paiement_commande_confirme
        paiement_commande_confirme(tx)


def echec_transaction(tx, statut='echouee', message=''):
    with transaction.atomic():
        tx = TransactionMobileMoney.objects.select_for_update().get(pk=tx.pk)
        if tx.statut != 'en_attente':
            return tx
        tx.statut = statut
        tx.message_erreur = message[:255]
        tx.save()
    if tx.vente_id:
        from apps.ventes.models import Paiement
        Paiement.objects.filter(transaction=tx, statut='en_attente').update(statut='echoue')
    log_action(f'paiement_{statut}', 'paiements', tx, niveau='warning', details={'message': message})
    return tx


def verifier_transaction(tx):
    """Interroge l'opérateur (si intégration API) et met à jour le statut ; gère l'expiration."""
    if tx.statut != 'en_attente':
        return tx
    try:
        statut, ref, payload = get_provider(tx.operateur).check_status(tx)
    except Exception:  # noqa
        statut, ref, payload = 'en_attente', None, {}
    if statut == 'confirmee':
        return confirmer_transaction(tx, ref, 'api', payload)
    if statut == 'echouee':
        return echec_transaction(tx, 'echouee', 'Refusée par l’opérateur')
    if tx.expire_at and tx.expire_at < timezone.now():
        return echec_transaction(tx, 'expiree', 'Délai de confirmation dépassé')
    return tx


def expirer_transactions():
    for tx in TransactionMobileMoney.objects.filter(statut='en_attente', expire_at__lt=timezone.now())[:200]:
        echec_transaction(tx, 'expiree', 'Délai de confirmation dépassé')
