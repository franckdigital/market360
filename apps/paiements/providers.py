"""
Intégrations Mobile Money.

- SandboxProvider : simulateur intégré (démonstration, formation, recette). Le paiement reste « en attente »
  jusqu'à une confirmation simulée — exactement comme en production où seule la confirmation opérateur compte.
- Fournisseurs « live » : MTN MoMo (Collection API), Orange Money (WebPay), Wave (Checkout API).
  Ils nécessitent les identifiants marchands fournis par chaque opérateur (variables d'environnement).

Règle de sécurité : une capture d'écran ou une déclaration du client ne suffit JAMAIS. Une transaction n'est
confirmée que par l'API/webhook de l'opérateur, un relevé opérateur, ou une validation manuelle encadrée
(responsable habilité + référence opérateur unique + motif, journalisée en niveau critique).
"""
import base64
import logging
import uuid

import requests
from django.conf import settings

logger = logging.getLogger(__name__)
CFG = settings.MARKET360


class ProviderError(Exception):
    pass


class BaseProvider:
    code = None

    def __init__(self, operateur):
        self.operateur = operateur

    def initiate(self, tx):
        raise NotImplementedError

    def check_status(self, tx):
        """Retourne ('confirmee'|'echouee'|'en_attente', reference_operateur, payload)."""
        return 'en_attente', None, {}


class SandboxProvider(BaseProvider):
    def initiate(self, tx):
        marchand = self.operateur.numero_marchand or 'M360-DEMO'
        return {
            'qr_payload': f'M360PAY|{self.operateur.code}|{marchand}|{int(tx.montant)}|{tx.reference}',
            'instructions': (f'Le client scanne le QR {self.operateur.nom} ou valide la demande envoyée '
                             f'au {tx.telephone or "son téléphone"}. En attente de confirmation opérateur…'),
            'payload': {'mode': 'sandbox'},
        }


class MTNMoMoProvider(BaseProvider):
    """MTN MoMo Collection API — requesttopay."""

    def _token(self):
        auth = base64.b64encode(f"{CFG['MTN_MOMO_API_USER']}:{CFG['MTN_MOMO_API_KEY']}".encode()).decode()
        r = requests.post(f"{CFG['MTN_MOMO_BASE_URL']}/collection/token/", timeout=15,
                          headers={'Authorization': f'Basic {auth}',
                                   'Ocp-Apim-Subscription-Key': CFG['MTN_MOMO_SUBSCRIPTION_KEY']})
        r.raise_for_status()
        return r.json()['access_token']

    def _headers(self, ref=None):
        h = {'Authorization': f'Bearer {self._token()}', 'X-Target-Environment': CFG['MTN_MOMO_TARGET_ENV'],
             'Ocp-Apim-Subscription-Key': CFG['MTN_MOMO_SUBSCRIPTION_KEY'], 'Content-Type': 'application/json'}
        if ref:
            h['X-Reference-Id'] = ref
        return h

    def initiate(self, tx):
        if not CFG['MTN_MOMO_SUBSCRIPTION_KEY']:
            raise ProviderError('Identifiants MTN MoMo non configurés.')
        ref = str(uuid.uuid5(uuid.NAMESPACE_URL, tx.reference))
        body = {'amount': str(int(tx.montant)), 'currency': 'XOF', 'externalId': tx.reference,
                'payer': {'partyIdType': 'MSISDN', 'partyId': tx.telephone},
                'payerMessage': 'Paiement Market360', 'payeeNote': tx.reference}
        r = requests.post(f"{CFG['MTN_MOMO_BASE_URL']}/collection/v1_0/requesttopay", json=body,
                          headers={**self._headers(ref),
                                   'X-Callback-Url': f"{CFG['PUBLIC_BASE_URL']}/api/paiements/webhook/mtn_momo/"},
                          timeout=20)
        if r.status_code not in (200, 202):
            raise ProviderError(f'MTN MoMo : {r.status_code} {r.text[:120]}')
        return {'instructions': f'Demande de paiement envoyée au {tx.telephone}. Le client valide avec son code secret.',
                'payload': {'x_reference_id': ref}}

    def check_status(self, tx):
        ref = tx.payload_initiation.get('x_reference_id')
        if not ref:
            return 'en_attente', None, {}
        r = requests.get(f"{CFG['MTN_MOMO_BASE_URL']}/collection/v1_0/requesttopay/{ref}", headers=self._headers(),
                         timeout=15)
        data = r.json() if r.ok else {}
        statut = {'SUCCESSFUL': 'confirmee', 'FAILED': 'echouee', 'REJECTED': 'echouee'}.get(data.get('status'),
                                                                                         'en_attente')
        return statut, data.get('financialTransactionId'), data


class OrangeMoneyProvider(BaseProvider):
    """Orange Money WebPay (Côte d'Ivoire)."""

    def _token(self):
        auth = base64.b64encode(f"{CFG['ORANGE_MONEY_CLIENT_ID']}:{CFG['ORANGE_MONEY_CLIENT_SECRET']}".encode()).decode()
        r = requests.post(f"{CFG['ORANGE_MONEY_BASE_URL']}/oauth/v3/token", data={'grant_type': 'client_credentials'},
                          headers={'Authorization': f'Basic {auth}'}, timeout=15)
        r.raise_for_status()
        return r.json()['access_token']

    def initiate(self, tx):
        if not CFG['ORANGE_MONEY_MERCHANT_KEY']:
            raise ProviderError('Identifiants Orange Money non configurés.')
        base = CFG['PUBLIC_BASE_URL']
        body = {'merchant_key': CFG['ORANGE_MONEY_MERCHANT_KEY'], 'currency': 'XOF', 'order_id': tx.reference,
                'amount': int(tx.montant), 'return_url': f'{base}/paiement/retour', 'cancel_url': f'{base}/paiement/annule',
                'notif_url': f'{base}/api/paiements/webhook/orange_money/', 'lang': 'fr', 'reference': 'Market360'}
        r = requests.post(f"{CFG['ORANGE_MONEY_BASE_URL']}/orange-money-webpay/ci/v1/webpayment", json=body,
                          headers={'Authorization': f'Bearer {self._token()}'}, timeout=20)
        if not r.ok:
            raise ProviderError(f'Orange Money : {r.status_code} {r.text[:120]}')
        data = r.json()
        return {'url_paiement': data.get('payment_url', ''), 'qr_payload': data.get('payment_url', ''),
                'instructions': 'Le client scanne le QR Orange Money et valide le paiement.',
                'payload': {'pay_token': data.get('pay_token'), 'notif_token': data.get('notif_token')}}

    def check_status(self, tx):
        body = {'order_id': tx.reference, 'amount': int(tx.montant), 'pay_token': tx.payload_initiation.get('pay_token')}
        r = requests.post(f"{CFG['ORANGE_MONEY_BASE_URL']}/orange-money-webpay/ci/v1/transactionstatus", json=body,
                          headers={'Authorization': f'Bearer {self._token()}'}, timeout=15)
        data = r.json() if r.ok else {}
        statut = {'SUCCESS': 'confirmee', 'FAILED': 'echouee', 'EXPIRED': 'echouee'}.get(data.get('status'),
                                                                                     'en_attente')
        return statut, data.get('txnid'), data


class WaveProvider(BaseProvider):
    """Wave Checkout API."""

    def _headers(self):
        return {'Authorization': f"Bearer {CFG['WAVE_API_KEY']}", 'Content-Type': 'application/json'}

    def initiate(self, tx):
        if not CFG['WAVE_API_KEY']:
            raise ProviderError('Clé API Wave non configurée.')
        base = CFG['PUBLIC_BASE_URL']
        body = {'amount': str(int(tx.montant)), 'currency': 'XOF', 'client_reference': tx.reference,
                'success_url': f'{base}/paiement/retour', 'error_url': f'{base}/paiement/annule'}
        r = requests.post(f"{CFG['WAVE_API_BASE_URL']}/v1/checkout/sessions", json=body, headers=self._headers(),
                          timeout=20)
        if not r.ok:
            raise ProviderError(f'Wave : {r.status_code} {r.text[:120]}')
        data = r.json()
        return {'url_paiement': data.get('wave_launch_url', ''), 'qr_payload': data.get('wave_launch_url', ''),
                'instructions': 'Le client scanne le QR Wave pour payer.', 'payload': {'session_id': data.get('id')}}

    def check_status(self, tx):
        sid = tx.payload_initiation.get('session_id')
        if not sid:
            return 'en_attente', None, {}
        r = requests.get(f"{CFG['WAVE_API_BASE_URL']}/v1/checkout/sessions/{sid}", headers=self._headers(), timeout=15)
        data = r.json() if r.ok else {}
        statut = {'succeeded': 'confirmee'}.get(data.get('payment_status'),
                                                'echouee' if data.get('checkout_status') == 'expired' else 'en_attente')
        return statut, data.get('transaction_id'), data


class ManualProvider(BaseProvider):
    """Opérateur sans API : paiement sur numéro marchand, validation manuelle encadrée obligatoire."""

    def initiate(self, tx):
        return {'instructions': (f'Paiement sur le numéro marchand {self.operateur.numero_marchand or "—"}. '
                                 'Un responsable doit valider avec la référence opérateur reçue par SMS marchand.'),
                'payload': {'mode': 'manuel'}}


LIVE_PROVIDERS = {'mtn_momo': MTNMoMoProvider, 'orange_money': OrangeMoneyProvider, 'wave': WaveProvider}


def get_provider(operateur):
    if CFG['MOMO_MODE'] == 'sandbox':
        return SandboxProvider(operateur)
    if operateur.integration == 'manuel':
        return ManualProvider(operateur)
    return LIVE_PROVIDERS.get(operateur.code, ManualProvider)(operateur)
