"""
Logique métier de la caisse.

Principe fondamental : une vente, une caisse de rattachement, plusieurs moyens de règlement,
une traçabilité financière complète.
"""
import secrets
import uuid
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.accounts.audit import log_action
from apps.accounts.services import authorize_supervisor
from apps.catalogue.models import Produit
from apps.core.exceptions import BusinessError
from apps.core.models import next_reference
from apps.core.utils import D0, dec, money, qty

from .models import (MODES_MOBILE, LigneRetour, LigneVente, Paiement, Retour, ScanSession, SessionCaisse, Vente)

MODES_LABELS = {'especes': 'Espèces', 'orange_money': 'Orange Money', 'mtn_momo': 'MTN MoMo',
                'moov_money': 'Moov Money', 'wave': 'Wave', 'carte': 'Carte bancaire'}


# ═══════════════════════════════════════════════════════════════════════════
# SESSIONS DE CAISSE
# ═══════════════════════════════════════════════════════════════════════════
@transaction.atomic
def ouvrir_session(caisse, user, fond_initial=None):
    from apps.organisation.models import Parametres
    if not caisse.actif:
        raise BusinessError('Cette caisse est désactivée.')
    fermer_sessions_expirees()
    par = Parametres.get()
    maintenant = timezone.localtime()
    if maintenant.time() < par.heure_ouverture_caisse:
        raise BusinessError(f"Les caisses ouvrent à {par.heure_ouverture_caisse:%Hh%M}. "
                            f"Réessayez à partir de {par.heure_ouverture_caisse:%Hh%M}.")
    if maintenant.time() >= par.heure_fermeture_auto:
        raise BusinessError(f"La journée de caisse est terminée (fermeture à {par.heure_fermeture_auto:%Hh%M}).")
    if par.fond_ouverture_zero:
        fond_initial = 0
    if SessionCaisse.objects.select_for_update().filter(caisse=caisse, statut='ouverte').exists():
        raise BusinessError(f'{caisse.nom} est déjà ouverte par un autre caissier.')
    existante = SessionCaisse.objects.filter(caissier=user, statut='ouverte').first()
    if existante:
        raise BusinessError(f'Vous avez déjà une session ouverte ({existante.caisse.nom}).')
    s = SessionCaisse.objects.create(
        reference=next_reference(f'SC{caisse.code}', daily=True), caisse=caisse, magasin=caisse.magasin, caissier=user,
        fond_initial=money(fond_initial if fond_initial not in (None, '') else caisse.fond_caisse_defaut))
    log_action('ouverture_caisse', 'ventes', s, details={'fond_initial': str(s.fond_initial), 'caisse': caisse.nom})
    return s


def rapport_session(session):
    """Rapport de clôture : ventilation par moyen de paiement et contrôle des espèces."""
    ventes = Vente.objects.filter(session=session)
    validees = ventes.filter(statut='validee')
    annulees = ventes.filter(statut='annulee', validated_at__isnull=False)
    retours = Retour.objects.filter(session=session)
    pay = Paiement.objects.filter(vente__in=validees, statut='confirme')
    par_mode = {m: float(pay.filter(mode=m).aggregate(t=Sum('montant'))['t'] or 0) for m in MODES_LABELS}
    remb_mode = {m: float(retours.filter(mode_remboursement=m).aggregate(t=Sum('montant_rembourse'))['t'] or 0)
                 for m in MODES_LABELS}
    brut = float(validees.aggregate(t=Sum('total_ttc'))['t'] or 0)
    remboursements = sum(remb_mode.values())
    especes_theoriques = float(session.fond_initial) + par_mode['especes'] - remb_mode['especes']
    mobile_total = sum(par_mode[m] for m in MODES_MOBILE)
    attente = ventes.filter(statut='attente_paiement')
    return {
        'session': session.reference, 'caisse': session.caisse.nom, 'caissier': str(session.caissier),
        'ouverture': session.ouverture_at.isoformat(),
        'fermeture': session.fermeture_at.isoformat() if session.fermeture_at else None,
        'nb_ventes': validees.count(),
        'ventes_brutes': brut,
        'remboursements': remboursements,
        'ventes_nettes': brut - remboursements,
        'nb_annulations': annulees.count(),
        'montant_annulations': float(annulees.aggregate(t=Sum('total_ttc'))['t'] or 0),
        'nb_retours': retours.count(),
        'total_remises': float(validees.aggregate(t=Sum('total_remise'))['t'] or 0),
        'par_mode': [{'mode': m, 'libelle': l, 'encaisse': par_mode[m], 'rembourse': remb_mode[m],
                      'net': par_mode[m] - remb_mode[m]} for m, l in MODES_LABELS.items()],
        'total_especes': par_mode['especes'] - remb_mode['especes'],
        'total_mobile_money': mobile_total - sum(remb_mode[m] for m in MODES_MOBILE),
        'total_carte': par_mode['carte'] - remb_mode['carte'],
        'total_encaisse_net': sum(par_mode.values()) - remboursements,
        'fond_initial': float(session.fond_initial),
        'especes_theoriques': especes_theoriques,
        'especes_comptees': float(session.especes_comptees) if session.especes_comptees is not None else None,
        'ecart_especes': (float(session.especes_comptees) - especes_theoriques)
        if session.especes_comptees is not None else None,
        'paiements_en_attente': attente.count(),
        'montant_en_attente': float(attente.aggregate(t=Sum('total_ttc'))['t'] or 0),
        'panier_moyen': round(brut / validees.count()) if validees.count() else 0,
    }


@transaction.atomic
def fermer_session(session, user, especes_comptees, billetage=None, observations='', justification='',
                   mode='normale', session_suivante=None):
    session = SessionCaisse.objects.select_for_update().get(pk=session.pk)
    if session.statut != 'ouverte':
        raise BusinessError('Cette session est déjà fermée.')
    if mode == 'normale' and session.caissier_id != user.id and not user.has_perm_code('caisse.valider_cloture'):
        raise BusinessError("Seul le caissier de la session ou un responsable peut la fermer.", status_code=403)
    attentes = Vente.objects.filter(session=session, statut='attente_paiement')
    if session_suivante is not None:
        # Relève / reprise : les paiements Mobile Money en cours suivent la caisse
        attentes.update(session=session_suivante)
    elif attentes.exists() and mode != 'auto':
        raise BusinessError('Des paiements Mobile Money sont encore en attente : finalisez-les ou annulez-les.')
    session.mode_fermeture = mode
    session.fermee_par = user
    session.statut = 'fermee'
    session.fermeture_at = timezone.now()
    session.especes_comptees = money(especes_comptees)
    session.billetage = billetage or {}
    session.observations = observations or ''
    session.justification_ecart = justification or ''
    r = rapport_session(session)
    session.especes_theoriques = money(r['especes_theoriques'])
    session.ecart_especes = session.especes_comptees - session.especes_theoriques
    r['ecart_especes'] = float(session.ecart_especes)
    session.rapport = r
    session.save()
    from apps.organisation.models import Parametres
    niveau = 'warning' if abs(session.ecart_especes) > Parametres.get().tolerance_ecart_caisse else 'info'
    log_action('fermeture_caisse', 'ventes', session, niveau=niveau,
               details={'especes_comptees': str(session.especes_comptees), 'ecart': str(session.ecart_especes),
                        'mode': mode, 'caissier': str(session.caissier), 'fermee_par': str(user)})
    return session


def _fin_de_journee(session, heure):
    """Instant de fermeture automatique de la journée où la session a été ouverte."""
    from datetime import datetime
    jour = timezone.localtime(session.ouverture_at).date()
    fin = timezone.make_aware(datetime.combine(jour, heure), timezone.get_current_timezone())
    return max(fin, session.ouverture_at)


def fermer_sessions_expirees():
    """Ferme les sessions restées ouvertes après l'heure de fermeture automatique (23h59 par défaut).

    Appelée par la tâche planifiée « fermer_caisses » et, par sécurité, à chaque ouverture / consultation
    de caisse : une caisse oubliée la veille est donc toujours fermée, même si la tâche n'a pas tourné.
    Les espèces n'ayant pas été comptées, la session attend le comptage du responsable à la validation.
    """
    from apps.organisation.models import Parametres
    heure = Parametres.get().heure_fermeture_auto
    maintenant = timezone.now()
    fermees = []
    for s in SessionCaisse.objects.filter(statut='ouverte').select_related('caisse', 'caissier'):
        fin = _fin_de_journee(s, heure)
        if maintenant < fin:
            continue
        with transaction.atomic():
            s = SessionCaisse.objects.select_for_update().get(pk=s.pk)
            if s.statut != 'ouverte':
                continue
            s.mode_fermeture = 'auto'
            s.fermee_par = None
            s.statut = 'fermee'
            s.fermeture_at = fin
            s.especes_comptees = None
            s.observations = (f'Fermeture automatique à {timezone.localtime(fin):%Hh%M} : '
                              f'la caisse n\'a pas été fermée par {s.caissier}. Espèces à compter par le responsable.')
            r = rapport_session(s)
            s.especes_theoriques = money(r['especes_theoriques'])
            s.ecart_especes = None
            s.rapport = r
            s.save()
            log_action('fermeture_auto_caisse', 'ventes', s, niveau='warning', user=False,
                       details={'caisse': s.caisse.nom, 'caissier': str(s.caissier), 'fermee_par': 'Système',
                                'fermeture_at': fin.isoformat(), 'especes_theoriques': str(s.especes_theoriques)})
            fermees.append(s)
    return fermees


def solde_veille(caissier):
    """Solde de la dernière journée travaillée (avant aujourd'hui) d'un caissier, toutes caisses confondues."""
    aujourdhui = timezone.localdate()
    derniere = (SessionCaisse.objects.filter(caissier=caissier, ouverture_at__date__lt=aujourdhui)
                .order_by('-ouverture_at').first())
    if not derniere:
        return None
    jour = timezone.localtime(derniere.ouverture_at).date()
    sessions = list(SessionCaisse.objects.filter(caissier=caissier, ouverture_at__date=jour)
                    .select_related('caisse', 'caissier').order_by('ouverture_at'))
    tot = {k: 0.0 for k in ('ventes_nettes', 'total_especes', 'total_mobile_money', 'total_carte',
                            'especes_theoriques')}
    nb_ventes, comptees, ecart, detail = 0, 0.0, 0.0, []
    a_compter = False
    for s in sessions:
        r = s.rapport if s.statut != 'ouverte' and s.rapport else rapport_session(s)
        for k in tot:
            tot[k] += float(r.get(k) or 0)
        nb_ventes += r.get('nb_ventes') or 0
        if s.especes_comptees is None:
            a_compter = True
        else:
            comptees += float(s.especes_comptees)
            ecart += float(s.ecart_especes or 0)
        detail.append({'id': s.pk, 'reference': s.reference, 'caisse': s.caisse.nom, 'statut': s.statut,
                       'statut_display': s.get_statut_display(), 'mode_fermeture': s.mode_fermeture,
                       'ouverture_at': s.ouverture_at.isoformat(),
                       'fermeture_at': s.fermeture_at.isoformat() if s.fermeture_at else None,
                       'ventes_nettes': r.get('ventes_nettes') or 0,
                       'especes_comptees': float(s.especes_comptees) if s.especes_comptees is not None else None,
                       'ecart_especes': float(s.ecart_especes) if s.ecart_especes is not None else None})
    return {'date': jour.isoformat(), 'nb_sessions': len(sessions), 'nb_ventes': nb_ventes, **tot,
            'especes_comptees': None if a_compter and not comptees else comptees,
            'ecart_especes': ecart, 'especes_a_compter': a_compter,
            'fermeture_auto': any(s.mode_fermeture == 'auto' for s in sessions), 'sessions': detail}


def _controle_entrant(caisse, entrant, sortant_id):
    if entrant.pk == sortant_id:
        raise BusinessError('La caissière qui prend le relais doit être une autre personne.')
    if not (entrant.has_perm_code('caisse.ouvrir') and entrant.has_perm_code('ventes.vendre')):
        raise BusinessError(f'{entrant} n\'est pas habilité(e) à tenir une caisse.', status_code=403)
    if not entrant.has_perm_code('multi_magasin') and entrant.magasin_id and entrant.magasin_id != caisse.magasin_id:
        raise BusinessError(f'{entrant} n\'est pas rattaché(e) au magasin de cette caisse.', status_code=403)
    autre = SessionCaisse.objects.filter(caissier=entrant, statut='ouverte').first()
    if autre:
        raise BusinessError(f'{entrant} a déjà une session ouverte ({autre.caisse.nom}) : elle doit d\'abord la fermer.')


def _nouvelle_session(caisse, caissier, fond, precedente):
    return SessionCaisse.objects.create(
        reference=next_reference(f'SC{caisse.code}', daily=True), caisse=caisse, magasin=caisse.magasin,
        caissier=caissier, fond_initial=money(fond), session_precedente=precedente)


def _relais(session, ferme_par, entrant, especes_comptees, billetage, observations, origine):
    _controle_entrant(session.caisse, entrant, session.caissier_id)
    nouvelle = _nouvelle_session(session.caisse, entrant, especes_comptees, session)
    fermer_session(session, ferme_par, especes_comptees, billetage, observations, mode='releve', session_suivante=nouvelle)
    log_action('releve_caisse', 'ventes', nouvelle, niveau='warning', details={
        'caisse': session.caisse.nom, 'sortante': str(session.caissier), 'entrante': str(entrant),
        'session_sortante': session.reference, 'session_entrante': nouvelle.reference, 'origine': origine,
        'especes_transmises': str(nouvelle.fond_initial), 'ecart': str(SessionCaisse.objects.get(pk=session.pk).ecart_especes)})
    return nouvelle


@transaction.atomic
def prendre_relais(caisse, entrant, sortante_payload, especes_comptees, billetage=None, observations=''):
    """
    Relève demandée par la caissière qui arrive (ex. depuis son téléphone, en scannant le QR de la caisse) :
    la caissière en poste — ou un responsable — confirme avec son identifiant + code PIN / mot de passe.
    """
    from apps.accounts.services import verify_credentials
    session = SessionCaisse.objects.select_for_update().select_related('caisse', 'caissier').filter(
        caisse=caisse, statut='ouverte').first()
    if session is None:
        raise BusinessError(f"{caisse.nom} n'a pas de session ouverte : ouvrez-la normalement.")
    if session.caissier_id == entrant.id:
        raise BusinessError('Cette caisse est déjà la vôtre.')
    sortante = verify_credentials(sortante_payload, f'relève {caisse.nom}', session)
    if sortante.id != session.caissier_id and not sortante.has_perm_code('caisse.valider_cloture'):
        raise BusinessError(f'La relève doit être confirmée par {session.caissier} (caissière en poste) ou par un responsable.',
                            status_code=403)
    return _relais(session, sortante, entrant, especes_comptees, billetage, observations, 'telephone')


@transaction.atomic
def passer_relais(session, user, entrant_payload, especes_comptees, billetage=None, observations=''):
    """
    Relève : la caissière en poste (ou un responsable) remet la caisse à une collègue présente.
    Les espèces sont comptées ensemble ; la collègue confirme avec son identifiant + code PIN / mot de passe.
    La session sortante est fermée (en attente de validation) et une nouvelle session s'ouvre avec ce fond.
    """
    from apps.accounts.services import verify_credentials
    session = SessionCaisse.objects.select_for_update().select_related('caisse').get(pk=session.pk)
    if session.statut != 'ouverte':
        raise BusinessError('Cette session est déjà fermée.')
    if session.caissier_id != user.id and not user.has_perm_code('caisse.valider_cloture'):
        raise BusinessError('Seule la caissière en poste ou un responsable peut passer le relais.', status_code=403)
    entrant = verify_credentials(entrant_payload, f'relève {session.caisse.nom}', session)
    return _relais(session, user, entrant, especes_comptees, billetage, observations, 'caisse')


@transaction.atomic
def reprendre_caisse(caisse, user, superviseur, especes_comptees, billetage=None, motif=''):
    """
    Reprise : la caissière en poste est indisponible (absente, malade…). Une collègue reprend sa caisse
    avec l'autorisation d'un responsable ; le tiroir est compté, la session absente est fermée.
    """
    from apps.accounts.notifications import notifier_responsables
    from apps.accounts.services import authorize_supervisor
    if not motif or len(motif.strip()) < 3:
        raise BusinessError('Le motif de la reprise est obligatoire (ex. caissière malade).')
    session = SessionCaisse.objects.select_for_update().select_related('caisse', 'caissier').filter(
        caisse=caisse, statut='ouverte').first()
    if session is None:
        raise BusinessError(f'{caisse.nom} n\'a pas de session ouverte : ouvrez-la normalement.')
    if session.caissier_id == user.id:
        raise BusinessError('Cette caisse est déjà la vôtre.')
    autorise = user if user.has_perm_code('caisse.valider_cloture') else authorize_supervisor(
        superviseur, 'ventes.autoriser', f'reprise {caisse.nom} ({session.caissier})', session)
    _controle_entrant(caisse, user, session.caissier_id)
    nouvelle = _nouvelle_session(caisse, user, especes_comptees, session)
    fermer_session(session, user, especes_comptees, billetage, f'Reprise par {user} : {motif}', mode='reprise',
                   session_suivante=nouvelle)
    ecart = SessionCaisse.objects.get(pk=session.pk).ecart_especes
    log_action('reprise_caisse', 'ventes', nouvelle, niveau='critique', details={
        'caisse': caisse.nom, 'caissiere_absente': str(session.caissier), 'reprise_par': str(user),
        'autorise_par': str(autorise), 'motif': motif, 'session_fermee': session.reference,
        'session_ouverte': nouvelle.reference, 'especes_comptees': str(nouvelle.fond_initial), 'ecart': str(ecart)})
    notifier_responsables(
        f'Reprise de caisse · {caisse.nom}',
        f'{user} a repris la caisse de {session.caissier} ({motif}). Espèces comptées : {nouvelle.fond_initial:.0f} FCFA, '
        f'écart {ecart:+.0f} FCFA. Autorisé par {autorise}.',
        categorie='reprise_caisse', niveau='critique', lien='/ventes/sessions', obj=session,
        magasin_id=caisse.magasin_id, exclure={user.pk})
    return nouvelle


@transaction.atomic
def valider_cloture(session, user, observations='', especes_comptees=None, billetage=None):
    """Clôture définitive par le responsable + transmission à la trésorerie (mouvements distincts des ventes)."""
    from apps.tresorerie.services import compte_par_defaut, enregistrer_mouvement
    session = SessionCaisse.objects.select_for_update().get(pk=session.pk)
    if session.statut != 'fermee':
        raise BusinessError('La session doit être fermée par le caissier avant validation.')
    r = session.rapport or rapport_session(session)
    if session.especes_comptees is None:
        # Fermeture automatique : le responsable compte le tiroir au moment de la validation
        if especes_comptees in (None, ''):
            raise BusinessError("Caisse fermée automatiquement : saisissez les espèces comptées dans le tiroir.")
        session.especes_comptees = money(especes_comptees)
        session.billetage = billetage or {}
        session.ecart_especes = session.especes_comptees - dec(session.especes_theoriques or 0)
        r = dict(r, especes_comptees=float(session.especes_comptees), ecart_especes=float(session.ecart_especes))
        session.rapport = r
    session.statut = 'cloturee'
    session.cloture_validee_par = user
    session.cloturee_at = timezone.now()
    if observations:
        session.observations = (session.observations + '\n' + observations).strip()
    session.save()
    libelle = f'Recette caisse {session.caisse.nom} — {session.reference}'
    # Espèces remises au coffre (recette nette = espèces comptées - fond de caisse)
    recette_especes = dec(session.especes_comptees or 0) - dec(session.fond_initial)
    if recette_especes > 0:
        c = compte_par_defaut('caisse', session.magasin_id)
        if c:
            enregistrer_mouvement(c, 'entree', 'recette_ventes', recette_especes, libelle, user,
                                  reference_source=session.reference, session=session)
    # Fonds électroniques détenus par les opérateurs (à rapprocher puis reverser)
    for ligne in r['par_mode']:
        if ligne['mode'] in MODES_MOBILE and ligne['net'] > 0:
            c = compte_par_defaut('mobile_money', operateur=ligne['mode'])
            if c:
                enregistrer_mouvement(c, 'entree', 'recette_ventes', ligne['net'], f"{libelle} ({ligne['libelle']})",
                                      user, reference_source=session.reference, session=session)
        if ligne['mode'] == 'carte' and ligne['net'] > 0:
            c = compte_par_defaut('banque', session.magasin_id)
            if c:
                enregistrer_mouvement(c, 'entree', 'recette_ventes', ligne['net'], f'{libelle} (cartes)', user,
                                      reference_source=session.reference, session=session)
    from apps.comptabilite.services import ecriture_ecart_caisse, safe_ecriture
    safe_ecriture(ecriture_ecart_caisse, session)
    log_action('cloture_caisse', 'ventes', session, niveau='warning',
               details={'valide_par': str(user), 'ecart': str(session.ecart_especes)})
    return session


# ═══════════════════════════════════════════════════════════════════════════
# CALCUL DU PANIER (toujours recalculé côté serveur)
# ═══════════════════════════════════════════════════════════════════════════
def _repartir(lignes, montant, cle):
    """Répartit une remise globale au prorata des lignes (arrondi au franc, reliquat sur la plus grosse ligne)."""
    montant = money(montant)
    base = sum((l['net'] for l in lignes), D0)
    if montant <= 0 or base <= 0:
        return
    reste = montant
    for l in lignes:
        part = money(montant * l['net'] / base)
        part = min(part, l['net'], reste)
        l[cle] += part
        l['net'] -= part
        reste -= part
    if reste > 0:
        for l in sorted(lignes, key=lambda x: -x['net']):
            p = min(reste, l['net'])
            l[cle] += p
            l['net'] -= p
            reste -= p
            if reste <= 0:
                break


def calculer_panier(lignes_input, magasin_id, client=None, remise_globale=0, points=0):
    from apps.clients.services import valeur_points
    from apps.promotions.engine import calculer_prix, promotions_actives
    if not lignes_input:
        raise BusinessError('Le panier est vide.')
    promos = promotions_actives(magasin_id)
    ids = [l.get('produit') for l in lignes_input]
    produits = {p.id: p for p in Produit.objects.filter(id__in=ids).select_related('taxe', 'unite', 'categorie')
                .prefetch_related('prix_magasins', 'codes_barres')}
    # Regroupe les lignes d'un même produit (scans multiples)
    regroupe = {}
    for l in lignes_input:
        pid = int(l.get('produit'))
        q = qty(l.get('quantite') or 1)
        if pid not in produits:
            raise BusinessError('Produit introuvable dans le panier.')
        if q <= 0:
            raise BusinessError('Quantité invalide.')
        entry = regroupe.setdefault(pid, {'quantite': D0, 'remise_manuelle': D0, 'code_barre': l.get('code_barre', '')})
        entry['quantite'] += q
        entry['remise_manuelle'] += money(l.get('remise') or 0)
    lignes = []
    for pid, e in regroupe.items():
        p = produits[pid]
        if not p.actif:
            raise BusinessError(f'« {p} » est désactivé et ne peut pas être vendu.')
        decimal_ok = p.vendu_au_poids or (p.unite and p.unite.decimale)
        if not decimal_ok and e['quantite'] != e['quantite'].to_integral_value():
            raise BusinessError(f'Quantité entière requise pour « {p} ».')
        calc = calculer_prix(p, e['quantite'], magasin_id, client, promos)
        brut = money(calc['prix_unitaire'] * e['quantite'])
        net = brut - calc['remise']
        rm = min(e['remise_manuelle'], net)
        lignes.append({'produit': p, 'quantite': e['quantite'], 'prix_unitaire': calc['prix_unitaire'], 'brut': brut,
                       'remise': calc['remise'], 'promotion': calc['promotion'], 'libelle_promotion': calc['libelle'] or '',
                       'remise_manuelle': rm, 'remise_fidelite': D0, 'net': net - rm, 'code_barre': e['code_barre']
                       or (p.code_barre_principal or '')})
    _repartir(lignes, remise_globale, 'remise_manuelle')
    remise_fidelite = D0
    if points:
        if not client:
            raise BusinessError('Identifiez le client pour utiliser ses points.')
        if points > client.points:
            raise BusinessError(f'Points insuffisants (solde : {client.points}).')
        remise_fidelite = min(money(valeur_points(points)), sum((l['net'] for l in lignes), D0))
        _repartir(lignes, remise_fidelite, 'remise_fidelite')
    for l in lignes:
        taux = dec(l['produit'].taux_tva)
        l['ttc'] = money(l['net'])
        l['ht'] = money(l['ttc'] / (1 + taux / 100))
        l['tva'] = l['ttc'] - l['ht']
        l['taux_tva'] = taux
    tot = lambda k: sum((l[k] for l in lignes), D0)  # noqa
    return {
        'lignes': lignes, 'total_brut': tot('brut'), 'total_promotions': tot('remise'),
        'total_remise_manuelle': tot('remise_manuelle'), 'remise_fidelite': remise_fidelite,
        'total_ht': tot('ht'), 'total_tva': tot('tva'), 'total_ttc': tot('ttc'),
    }


def _controle_remise(user, panier, superviseur):
    """Remise manuelle : plafonnée pour le caissier, au-delà autorisation responsable obligatoire."""
    from apps.organisation.models import Parametres
    manuelle = panier['total_remise_manuelle']
    if manuelle <= 0:
        return None
    base = panier['total_brut'] - panier['total_promotions']
    pct = (manuelle / base * 100) if base else Decimal(100)
    if user.has_perm_code('ventes.autoriser'):
        return user
    if user.has_perm_code('ventes.remise') and pct <= Parametres.get().remise_max_caissier_pct:
        return None
    return authorize_supervisor(superviseur, 'ventes.autoriser', f'remise exceptionnelle {pct:.1f}%')


# ═══════════════════════════════════════════════════════════════════════════
# ENCAISSEMENT
# ═══════════════════════════════════════════════════════════════════════════
def _session_utilisable(session, user):
    if session is None:
        raise BusinessError("Ouvrez d'abord une session de caisse.")
    if session.statut != 'ouverte':
        raise BusinessError('Cette session de caisse est fermée : aucune vente ne peut y être rattachée.',
                            code='session_fermee')
    if session.caissier_id != user.id:
        raise BusinessError("Cette session de caisse appartient à un autre caissier.", status_code=403)


def checkout(data, user):
    """
    Enregistre une vente avec un ou plusieurs règlements.
    data = {client_uuid, session, client, lignes:[{produit, quantite, remise, code_barre}], remise_globale,
            points_utilises, superviseur:{login,password|pin}, paiements:[{mode, montant, montant_recu, telephone,
            reference}], hors_ligne, created_at, note}
    """
    from apps.clients.models import Client
    from apps.paiements.models import OperateurMobileMoney
    from apps.paiements.services import initier_transaction

    client_uuid = data.get('client_uuid')
    if client_uuid:
        existante = Vente.objects.filter(client_uuid=client_uuid).first()
        if existante:
            return existante, True  # idempotence : jamais deux fois la même vente
    session = SessionCaisse.objects.select_related('caisse', 'magasin').filter(pk=data.get('session')).first()
    if session and session.statut == 'ouverte' and not data.get('hors_ligne'):
        from apps.organisation.models import Parametres
        heure = Parametres.get().heure_fermeture_auto
        if timezone.now() >= _fin_de_journee(session, heure):
            # Écran resté ouvert après l'heure de fermeture : la session est fermée, aucune vente n'y est ajoutée
            fermer_sessions_expirees()
            raise BusinessError(f'Journée de caisse terminée : la caisse a été fermée automatiquement à {heure:%Hh%M}. '
                                f'Ouvrez une nouvelle session pour continuer.', code='session_fermee')
    _session_utilisable(session, user)
    client = Client.objects.filter(pk=data.get('client'), actif=True).first() if data.get('client') else None
    points = int(data.get('points_utilises') or 0)
    panier = calculer_panier(data.get('lignes') or [], session.magasin_id, client, data.get('remise_globale') or 0,
                             points)
    autorise_par = _controle_remise(user, panier, data.get('superviseur'))
    total = panier['total_ttc']

    # ── Contrôle des règlements (règle : la somme des paiements couvre le montant dû) ──
    paiements_in = [p for p in (data.get('paiements') or []) if p.get('mode')]
    if not paiements_in and total > 0:
        raise BusinessError('Sélectionnez un moyen de paiement.')
    hors_ligne = bool(data.get('hors_ligne'))
    electroniques = [p for p in paiements_in if p['mode'] != 'especes']
    especes = [p for p in paiements_in if p['mode'] == 'especes']
    for p in paiements_in:
        if p['mode'] not in MODES_LABELS:
            raise BusinessError(f"Moyen de paiement inconnu : {p['mode']}")
        if money(p.get('montant') or p.get('montant_recu') or 0) <= 0:
            raise BusinessError(f"Montant invalide pour {MODES_LABELS[p['mode']]}.")
    total_electronique = sum((money(p.get('montant') or 0) for p in electroniques), D0)
    if total_electronique > total:
        raise BusinessError('Le montant des paiements électroniques dépasse le total à payer.')
    besoin_especes = total - total_electronique
    recu_especes = sum((money(p.get('montant_recu') or p.get('montant') or 0) for p in especes), D0)
    if besoin_especes > 0 and recu_especes < besoin_especes:
        raise BusinessError(f'Paiement insuffisant : il manque {besoin_especes - recu_especes:.0f} FCFA.',
                            code='paiement_insuffisant')
    if besoin_especes == 0 and recu_especes > 0:
        raise BusinessError('Les paiements électroniques couvrent déjà le total : retirez le paiement en espèces.')
    if hors_ligne and any(p['mode'] in MODES_MOBILE for p in electroniques):
        raise BusinessError('Hors connexion, seules les ventes en espèces sont autorisées.', code='hors_ligne_momo')
    operateurs = {}
    for p in electroniques:
        if p['mode'] in MODES_MOBILE:
            op = OperateurMobileMoney.objects.filter(code=p['mode'], actif=True).first()
            if not op:
                raise BusinessError(f"{MODES_LABELS[p['mode']]} n'est pas activé.")
            operateurs[p['mode']] = op

    created_at = timezone.now()
    if hors_ligne and data.get('created_at'):
        created_at = parse_datetime(str(data['created_at'])) or created_at

    with transaction.atomic():
        vente = Vente.objects.create(
            numero=next_reference(f'TK{session.magasin.code}', daily=True), client_uuid=client_uuid or uuid.uuid4(),
            session=session, caisse=session.caisse, magasin=session.magasin, caissier=user, client=client,
            statut='attente_paiement', total_brut=panier['total_brut'],
            total_remise=panier['total_promotions'] + panier['total_remise_manuelle'],
            remise_fidelite=panier['remise_fidelite'], total_ht=panier['total_ht'], total_tva=panier['total_tva'],
            total_ttc=total, montant_recu=recu_especes + total_electronique,
            monnaie_rendue=max(recu_especes - besoin_especes, D0), points_utilises=points,
            remise_autorisee_par=autorise_par, hors_ligne=hors_ligne, note=(data.get('note') or '')[:255],
            created_at=created_at)
        LigneVente.objects.bulk_create([LigneVente(
            vente=vente, produit=l['produit'], designation=l['produit'].designation, code_barre=l['code_barre'][:64],
            quantite=l['quantite'], prix_unitaire=l['prix_unitaire'],
            remise=l['remise'] + l['remise_fidelite'], remise_manuelle=l['remise_manuelle'],
            promotion=l['promotion'], libelle_promotion=l['libelle_promotion'][:150], taux_tva=l['taux_tva'],
            montant_ht=l['ht'], montant_tva=l['tva'], montant_ttc=l['ttc'], cout_unitaire=l['produit'].prix_achat,
        ) for l in panier['lignes']])
        if besoin_especes > 0:
            Paiement.objects.create(vente=vente, mode='especes', montant=besoin_especes, montant_recu=recu_especes,
                                    monnaie_rendue=recu_especes - besoin_especes, statut='confirme')
        for p in electroniques:
            montant = money(p['montant'])
            if p['mode'] == 'carte':
                Paiement.objects.create(vente=vente, mode='carte', montant=montant, montant_recu=montant,
                                        statut='confirme', reference_externe=(p.get('reference') or '')[:80])
            else:
                pai = Paiement.objects.create(vente=vente, mode=p['mode'], montant=montant, montant_recu=montant,
                                              statut='en_attente')
                tx = initier_transaction(operateurs[p['mode']], montant, p.get('telephone', ''), vente=vente,
                                         magasin=vente.magasin, user=user)
                pai.transaction = tx
                pai.save(update_fields=['transaction'])
        if autorise_par and autorise_par != user:
            log_action('remise_autorisee', 'ventes', vente, niveau='warning',
                       details={'superviseur': str(autorise_par), 'remise': str(panier['total_remise_manuelle'])})
    if not vente.paiements.exclude(statut='confirme').exists():
        finaliser_vente(vente)
    vente.refresh_from_db()
    return vente, False


@transaction.atomic
def finaliser_vente(vente):
    """Validation : sortie de stock, fidélité, comptabilité. N'a lieu qu'une fois tous les paiements confirmés."""
    from apps.clients.models import Client
    from apps.clients.services import mouvement_points, points_pour_montant
    from apps.stocks.services import sortie
    vente = Vente.objects.select_for_update().get(pk=vente.pk)
    if vente.statut != 'attente_paiement':
        return vente
    paiements = list(vente.paiements.all())
    if any(p.statut != 'confirme' for p in paiements):
        return vente
    if sum((p.montant for p in paiements), D0) < vente.total_ttc:
        raise BusinessError('Règlements insuffisants pour valider la vente.')
    cout = D0
    for l in vente.lignes.select_related('produit'):
        sortie(l.produit, vente.magasin, l.quantite, 'vente', user=vente.caissier, reference=vente.numero,
               motif=f'Vente {vente.numero}', controle_negatif=False)
        cout += l.cout_unitaire * l.quantite
    vente.cout_total = money(cout)
    vente.statut = 'validee'
    vente.validated_at = timezone.now()
    if vente.client_id:
        client = Client.objects.select_for_update().get(pk=vente.client_id)
        if vente.points_utilises:
            mouvement_points(client, -vente.points_utilises, 'utilisation', f'Vente {vente.numero}', vente)
        vente.points_gagnes = points_pour_montant(vente.total_ttc)
        if vente.points_gagnes:
            mouvement_points(client, vente.points_gagnes, 'gain', f'Achat {vente.numero}', vente)
        client.refresh_from_db()
        client.total_achats += vente.total_ttc
        client.nb_visites += 1
        client.derniere_visite = vente.validated_at
        client.recalculer_niveau()
        client.save(update_fields=['total_achats', 'nb_visites', 'derniere_visite', 'niveau'])
    vente.save()
    from apps.comptabilite.services import ecriture_vente, safe_ecriture
    safe_ecriture(ecriture_vente, vente)
    return vente


def paiement_confirme(tx):
    Paiement.objects.filter(transaction=tx).update(statut='confirme')
    if tx.vente_id:
        vente = Vente.objects.get(pk=tx.vente_id)
        if vente.statut == 'attente_paiement':
            finaliser_vente(vente)


@transaction.atomic
def abandonner_vente(vente, user, motif=''):
    """Annule une vente NON validée (paiement Mobile Money échoué ou abandonné) — aucun impact stock."""
    from apps.paiements.models import TransactionMobileMoney
    vente = Vente.objects.select_for_update().get(pk=vente.pk)
    if vente.statut != 'attente_paiement':
        raise BusinessError('Seule une vente en attente de paiement peut être abandonnée.')
    if vente.paiements.filter(transaction__statut='confirmee').exists():
        raise BusinessError('Un paiement Mobile Money a été confirmé : la vente sera validée automatiquement.')
    TransactionMobileMoney.objects.filter(vente=vente, statut='en_attente').update(statut='annulee')
    vente.paiements.update(statut='annule')
    vente.statut = 'annulee'
    vente.annulee_at = timezone.now()
    vente.annulee_par = user
    vente.motif_annulation = motif or 'Paiement non abouti'
    vente.save()
    log_action('abandon_vente', 'ventes', vente, details={'motif': vente.motif_annulation})
    return vente


def mode_annulation(vente, user):
    """
    Qui doit autoriser l'annulation de cette vente ?
      'droit'       : l'utilisateur a le droit d'annuler (rôle ou autorisation individuelle donnée par l'admin) ;
      'seuil'       : petite annulation récente, permise sans responsable par les paramètres ;
      'responsable' : un responsable doit valider (choisi dans la liste, code PIN ou mot de passe).
    """
    from apps.organisation.models import Parametres
    if user.has_perm_code('ventes.annuler'):
        return 'droit'
    p = Parametres.get()
    if p.annulation_libre_montant and vente.total_ttc <= p.annulation_libre_montant \
            and (not p.annulation_libre_delai
                 or timezone.now() - (vente.validated_at or vente.created_at) <= timedelta(minutes=p.annulation_libre_delai)) \
            and (not p.annulation_libre_propres_ventes or vente.caissier_id == user.id):
        return 'seuil'
    return 'responsable'


@transaction.atomic
def annuler_vente(vente, user, motif, superviseur=None):
    """Annulation d'une vente validée : autorisation (selon le mode), motif, contre-passation complète."""
    from apps.clients.services import mouvement_points
    from apps.paiements.models import TransactionMobileMoney
    from apps.stocks.services import mouvement
    vente = Vente.objects.select_for_update().select_related('session').get(pk=vente.pk)
    if vente.statut != 'validee':
        raise BusinessError('Seule une vente validée peut être annulée.')
    if not motif:
        raise BusinessError("Le motif d'annulation est obligatoire.")
    if vente.session and vente.session.statut != 'ouverte':
        raise BusinessError('La caisse de cette vente est clôturée : effectuez un retour/remboursement.')
    if vente.retours.exists():
        raise BusinessError('Cette vente a déjà fait l’objet de retours : annulation impossible.')
    mode = mode_annulation(vente, user)
    autorise = user if mode in ('droit', 'seuil') else authorize_supervisor(
        superviseur, 'ventes.annuler', f'annulation vente {vente.numero}', vente)
    for l in vente.lignes.select_related('produit'):
        mouvement(l.produit, vente.magasin, l.quantite, 'annulation_vente', user=user, reference=vente.numero,
                  motif=f'Annulation {vente.numero} : {motif}')
    for p in vente.paiements.all():
        if p.transaction_id:
            TransactionMobileMoney.objects.filter(pk=p.transaction_id, statut='confirmee').update(statut='a_rembourser')
        p.statut = 'annule'
        p.save(update_fields=['statut'])
    if vente.client_id:
        if vente.points_gagnes:
            try:
                mouvement_points(vente.client, -vente.points_gagnes, 'annulation', f'Annulation {vente.numero}', vente)
            except BusinessError:
                pass
        if vente.points_utilises:
            mouvement_points(vente.client, vente.points_utilises, 'annulation', f'Restitution {vente.numero}', vente)
        vente.client.total_achats = max(vente.client.total_achats - vente.total_ttc, D0)
        vente.client.save(update_fields=['total_achats'])
    vente.statut = 'annulee'
    vente.annulee_at = timezone.now()
    vente.annulee_par = user
    vente.annulation_autorisee_par = autorise
    vente.motif_annulation = motif[:255]
    vente.save()
    from apps.comptabilite.services import ecriture_annulation_vente, safe_ecriture
    safe_ecriture(ecriture_annulation_vente, vente)
    log_action('annulation_vente', 'ventes', vente, niveau='critique', details={
        'motif': motif, 'montant': str(vente.total_ttc), 'autorise_par': str(autorise), 'caissier': str(vente.caissier),
        'annulee_par': str(user), 'mode_autorisation': mode, 'session': getattr(vente.session, 'reference', ''),
        'caisse': getattr(vente.caisse, 'nom', '')})
    from apps.accounts.notifications import notifier_responsables
    libelle_mode = {'droit': 'droit d\'annulation', 'seuil': 'petit montant, sans responsable',
                    'responsable': f'autorisée par {autorise}'}[mode]
    notifier_responsables(
        f'Annulation de vente · {vente.numero}',
        f'{fcfa_txt(vente.total_ttc)} annulée par {user}'
        f'{" (" + vente.caisse.nom + ")" if vente.caisse_id else ""} — {libelle_mode}. Motif : {motif}',
        categorie='annulation_vente', niveau='critique', lien='/ventes/historique', obj=vente,
        magasin_id=vente.magasin_id, exclure={user.pk})
    return vente


def fcfa_txt(v):
    return f'{float(v):,.0f} FCFA'.replace(',', ' ')


@transaction.atomic
def retour_marchandises(vente, user, lignes_retour, mode, motif, superviseur=None, session_id=None):
    """Retour partiel ou total, rattaché à la vente initiale, avec remboursement tracé."""
    from apps.stocks.services import mouvement
    vente = Vente.objects.select_for_update().get(pk=vente.pk)
    if vente.statut != 'validee':
        raise BusinessError('Seule une vente validée peut faire l’objet d’un retour.')
    if not motif:
        raise BusinessError('Le motif du retour est obligatoire.')
    autorise = user if user.has_perm_code('ventes.rembourser') else authorize_supervisor(
        superviseur, 'ventes.rembourser', f'retour sur {vente.numero}', vente)
    session = None
    if mode == 'especes':
        session = SessionCaisse.objects.filter(pk=session_id, statut='ouverte').first() if session_id else \
            SessionCaisse.objects.filter(caissier=user, statut='ouverte').first()
        if not session:
            raise BusinessError('Un remboursement en espèces nécessite une session de caisse ouverte.')
    lv = {l.id: l for l in vente.lignes.select_related('produit')}
    retour = Retour.objects.create(reference=next_reference('RT', daily=True), vente=vente, session=session,
                                   motif=motif[:255], mode_remboursement=mode, effectue_par=user, autorise_par=autorise,
                                   statut_remboursement='a_effectuer' if mode in MODES_MOBILE else 'effectue')
    total_ttc = total_ht = D0
    for item in lignes_retour:
        l = lv.get(int(item.get('ligne')))
        q = qty(item.get('quantite') or 0)
        if not l or q <= 0:
            continue
        if q > l.quantite - l.quantite_retournee:
            raise BusinessError(f'Quantité retournée supérieure à la quantité vendue ({l.designation}).')
        ttc = money(l.montant_ttc * q / l.quantite)
        ht = money(l.montant_ht * q / l.quantite)
        remettre = item.get('remettre_en_stock', True)
        LigneRetour.objects.create(retour=retour, ligne_vente=l, quantite=q, montant_ttc=ttc, remis_en_stock=remettre)
        l.quantite_retournee += q
        l.save(update_fields=['quantite_retournee'])
        if remettre:
            mouvement(l.produit, vente.magasin, q, 'retour_client', user=user, reference=retour.reference,
                      motif=f'Retour {vente.numero} : {motif}')
        total_ttc += ttc
        total_ht += ht
    if total_ttc <= 0:
        raise BusinessError('Aucune ligne à retourner.')
    retour.montant_rembourse = total_ttc
    retour.montant_ht = total_ht
    retour.montant_tva = total_ttc - total_ht
    retour.save()
    from apps.comptabilite.services import ecriture_retour, safe_ecriture
    safe_ecriture(ecriture_retour, retour)
    log_action('retour_remboursement', 'ventes', retour, niveau='warning', details={
        'vente': vente.numero, 'montant': str(total_ttc), 'mode': mode, 'autorise_par': str(autorise)})
    return retour


# ═══════════════════════════════════════════════════════════════════════════
# SCANNER MOBILE APPAIRÉ
# ═══════════════════════════════════════════════════════════════════════════
def creer_scan_session(user, caisse=None, contexte='caisse'):
    # Un appairage encore valide pour cette caisse est réutilisé : le téléphone déjà relié reste relié
    if caisse is not None:
        existant = ScanSession.objects.filter(user=user, caisse=caisse, contexte=contexte, actif=True,
                                              expires_at__gt=timezone.now()).order_by('-created_at').first()
        if existant:
            ScanSession.objects.filter(user=user, contexte=contexte, actif=True).exclude(pk=existant.pk).update(actif=False)
            return existant
    ScanSession.objects.filter(user=user, contexte=contexte, actif=True).update(actif=False)
    alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
    while True:
        code = ''.join(secrets.choice(alphabet) for _ in range(6))
        if not ScanSession.objects.filter(code=code).exists():
            break
    return ScanSession.objects.create(code=code, user=user, caisse=caisse, contexte=contexte,
                                      expires_at=timezone.now() + timedelta(hours=14))


def scan_session_active(code):
    return ScanSession.objects.filter(code=(code or '').upper().strip(), actif=True,
                                      expires_at__gt=timezone.now()).first()
