"""Commandes en ligne : réservation du stock à la commande, conversion en vente (canal en ligne) à la livraison."""
import uuid

from django.db import transaction
from django.utils import timezone

from apps.accounts.audit import log_action
from apps.core.exceptions import BusinessError
from apps.core.models import next_reference
from apps.core.utils import D0, money

from .models import CommandeClient, LigneCommandeClient

TRANSITIONS = {
    'nouvelle': ['confirmee', 'annulee'],
    'confirmee': ['en_preparation', 'annulee'],
    'en_preparation': ['prete', 'annulee'],
    'prete': ['en_livraison', 'livree', 'annulee'],
    'en_livraison': ['livree', 'annulee'],
}


def _reserver_lignes(commande, liberer=False):
    from apps.stocks.services import reserver
    for l in commande.lignes.select_related('produit'):
        reserver(l.produit, commande.magasin, l.quantite, liberer=liberer)


@transaction.atomic
def creer_commande(data, magasin, user=None):
    from apps.clients.models import Client
    from apps.stocks.models import Stock
    from apps.ventes.services import calculer_panier
    lignes = data.get('lignes') or []
    if not data.get('nom_client') or not data.get('telephone'):
        raise BusinessError('Nom et téléphone sont obligatoires.')
    if data.get('mode_livraison') == 'livraison' and not data.get('adresse_livraison'):
        raise BusinessError("L'adresse de livraison est obligatoire.")
    client = Client.objects.filter(telephone=data['telephone'], actif=True).first()
    panier = calculer_panier(lignes, magasin.id, client)
    for l in panier['lignes']:
        p = l['produit']
        if not p.visible_en_ligne:
            raise BusinessError(f'« {p} » n\'est pas disponible en ligne.')
        s = Stock.objects.filter(produit=p, magasin=magasin).first()
        dispo = s.disponible if s else D0
        if dispo < l['quantite']:
            raise BusinessError(f'Stock insuffisant pour « {p} » (disponible : {max(dispo, D0):g}).',
                                code='stock_insuffisant')
    frais = money(data.get('frais_livraison') or 0) if data.get('mode_livraison') == 'livraison' else D0
    cmd = CommandeClient.objects.create(
        numero=next_reference('CMD', daily=True), magasin=magasin, client=client,
        nom_client=data['nom_client'][:150], telephone=data['telephone'][:30], email=data.get('email', '')[:254],
        mode_livraison=data.get('mode_livraison') or 'retrait', adresse_livraison=data.get('adresse_livraison', '')[:255],
        creneau=data.get('creneau', '')[:60], mode_paiement=data.get('mode_paiement') or 'a_la_livraison',
        total_brut=panier['total_brut'], total_remise=panier['total_promotions'], total_ht=panier['total_ht'],
        total_tva=panier['total_tva'], total_ttc=panier['total_ttc'], frais_livraison=frais,
        note=data.get('note', '')[:255])
    LigneCommandeClient.objects.bulk_create([LigneCommandeClient(
        commande=cmd, produit=l['produit'], designation=l['produit'].designation, quantite=l['quantite'],
        prix_unitaire=l['prix_unitaire'], remise=l['remise'], promotion=l['promotion'], taux_tva=l['taux_tva'],
        montant_ht=l['ht'], montant_tva=l['tva'], montant_ttc=l['ttc']) for l in panier['lignes']])
    _reserver_lignes(cmd)
    log_action('commande_en_ligne', 'ecommerce', cmd, user=user, details={'total': str(cmd.total_a_payer)})
    return cmd


def initier_paiement(commande, telephone=''):
    from apps.paiements.models import OperateurMobileMoney
    from apps.paiements.services import initier_transaction
    if commande.paye:
        raise BusinessError('Commande déjà payée.')
    if commande.statut == 'annulee':
        raise BusinessError('Commande annulée.')
    op = OperateurMobileMoney.objects.filter(code=commande.mode_paiement, actif=True).first()
    if not op:
        raise BusinessError('Moyen de paiement indisponible.')
    en_cours = commande.transactions_momo.filter(statut='en_attente').first()
    if en_cours:
        return en_cours
    return initier_transaction(op, commande.total_a_payer, telephone or commande.telephone, commande=commande,
                               magasin=commande.magasin)


def paiement_commande_confirme(tx):
    with transaction.atomic():
        cmd = CommandeClient.objects.select_for_update().get(pk=tx.commande_id)
        if cmd.paye:
            return cmd
        cmd.paye = True
        if cmd.statut == 'nouvelle':
            cmd.statut = 'confirmee'
        cmd.save(update_fields=['paye', 'statut', 'updated_at'])
    log_action('paiement_commande', 'ecommerce', cmd, details={'transaction': tx.reference})
    return cmd


@transaction.atomic
def changer_statut(commande, statut, user, motif=''):
    commande = CommandeClient.objects.select_for_update().get(pk=commande.pk)
    if statut not in TRANSITIONS.get(commande.statut, []):
        raise BusinessError(f'Transition impossible : {commande.get_statut_display()} → {statut}.')
    if statut == 'livree':
        return livrer(commande, user)
    if statut == 'annulee':
        if commande.paye:
            commande.transactions_momo.filter(statut='confirmee').update(statut='a_rembourser')
        _reserver_lignes(commande, liberer=True)
        commande.motif_annulation = motif[:255]
    commande.statut = statut
    commande.traite_par = user
    commande.save()
    log_action(f'commande_{statut}', 'ecommerce', commande, user=user, details={'motif': motif} if motif else None)
    return commande


@transaction.atomic
def livrer(commande, user):
    """Livraison / retrait : la commande devient une vente validée (stock, fidélité, comptabilité, trésorerie)."""
    from apps.tresorerie.services import compte_par_defaut, enregistrer_mouvement
    from apps.ventes.models import LigneVente, Paiement, Vente
    from apps.ventes.services import finaliser_vente
    if commande.vente_id:
        raise BusinessError('Commande déjà livrée.')
    if commande.mode_paiement != 'a_la_livraison' and not commande.paye:
        raise BusinessError("Le paiement Mobile Money de cette commande n'est pas confirmé.")
    _reserver_lignes(commande, liberer=True)
    vente = Vente.objects.create(
        numero=next_reference('WEB', daily=True), client_uuid=uuid.uuid4(), canal='en_ligne', session=None,
        magasin=commande.magasin, caissier=user, client=commande.client, statut='attente_paiement',
        total_brut=commande.total_brut, total_remise=commande.total_remise, total_ht=commande.total_ht,
        total_tva=commande.total_tva, total_ttc=commande.total_ttc, montant_recu=commande.total_ttc,
        note=f'Commande en ligne {commande.numero}', created_at=timezone.now())
    LigneVente.objects.bulk_create([LigneVente(
        vente=vente, produit=l.produit, designation=l.designation, quantite=l.quantite,
        prix_unitaire=l.prix_unitaire, remise=l.remise, promotion=l.promotion, taux_tva=l.taux_tva,
        montant_ht=l.montant_ht, montant_tva=l.montant_tva, montant_ttc=l.montant_ttc,
        cout_unitaire=l.produit.prix_achat) for l in commande.lignes.select_related('produit')])
    if commande.mode_paiement == 'a_la_livraison':
        Paiement.objects.create(vente=vente, mode='especes', montant=commande.total_ttc,
                                montant_recu=commande.total_ttc, statut='confirme')
        compte = compte_par_defaut('caisse', commande.magasin_id)
    else:
        tx = commande.transactions_momo.filter(statut='confirmee').first()
        if tx:
            tx.vente = vente
            tx.save(update_fields=['vente'])
        Paiement.objects.create(vente=vente, mode=commande.mode_paiement, montant=commande.total_ttc,
                                montant_recu=commande.total_ttc, statut='confirme', transaction=tx)
        compte = compte_par_defaut('mobile_money', commande.magasin_id, commande.mode_paiement)
    finaliser_vente(vente)
    if compte:
        enregistrer_mouvement(compte, 'entree', 'commande_en_ligne', commande.total_a_payer,
                              f'Commande en ligne {commande.numero}', user=user, tiers=commande.nom_client,
                              reference_source=commande.numero)
    commande.vente = vente
    commande.statut = 'livree'
    commande.paye = True
    commande.livree_at = timezone.now()
    commande.traite_par = user
    commande.save()
    log_action('commande_livree', 'ecommerce', commande, user=user, details={'vente': vente.numero})
    return commande
