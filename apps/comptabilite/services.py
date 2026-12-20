"""
Génération automatique des écritures comptables (SYSCOHADA).
Chaque pièce source (vente, facture, règlement…) produit une écriture unique et équilibrée.
"""
from collections import defaultdict

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.exceptions import BusinessError
from apps.core.models import next_reference
from apps.core.utils import D0, dec

from .models import CompteComptable, Ecriture, Journal, LigneEcriture
from .plan import COMPTE_DEPENSE, COMPTE_MODE, COMPTE_TYPE_TRESORERIE, JOURNAUX, PLAN_SYSCOHADA

_PLAN = dict(PLAN_SYSCOHADA)


def compte(numero):
    c = CompteComptable.objects.filter(numero=numero).first()
    if c:
        return c
    return CompteComptable.objects.create(numero=numero, intitule=_PLAN.get(numero, f'Compte {numero}'))


def journal(code):
    j = Journal.objects.filter(code=code).first()
    if j:
        return j
    meta = next((x for x in JOURNAUX if x[0] == code), (code, code, 'od'))
    return Journal.objects.create(code=meta[0], intitule=meta[1], type=meta[2])


def compte_tresorerie(ct):
    """Compte comptable associé à un compte de trésorerie."""
    if ct.compte_comptable:
        return ct.compte_comptable
    if ct.type == 'mobile_money' and ct.operateur in COMPTE_MODE:
        return COMPTE_MODE[ct.operateur]
    return COMPTE_TYPE_TRESORERIE.get(ct.type, '471')


def creer_ecriture(code_journal, date, libelle, lignes, piece='', source_type=None, source_id=None, magasin=None,
                   user=None, automatique=True):
    """lignes = [(numero_compte, debit, credit, libelle, tiers)]"""
    lignes = [(n, dec(d), dec(c), l, t) for n, d, c, l, t in lignes if dec(d) != 0 or dec(c) != 0]
    td = sum((l[1] for l in lignes), D0)
    tc = sum((l[2] for l in lignes), D0)
    if not lignes:
        return None
    if td.quantize(dec('0.01')) != tc.quantize(dec('0.01')):
        raise BusinessError(f'Écriture déséquilibrée ({td} ≠ {tc}) : {libelle}')
    e = Ecriture.objects.create(
        numero=next_reference(f'EC-{code_journal}', width=7), journal=journal(code_journal), date=date,
        libelle=libelle[:255], piece=piece[:60], source_type=source_type, source_id=str(source_id) if source_id else None,
        magasin=magasin, automatique=automatique, created_by=user)
    LigneEcriture.objects.bulk_create([
        LigneEcriture(ecriture=e, compte=compte(n), debit=d, credit=c, libelle=(l or libelle)[:255], tiers=(t or '')[:150])
        for n, d, c, l, t in lignes])
    return e


def safe_ecriture(fn, *args, **kwargs):
    """La comptabilité ne doit jamais bloquer une opération commerciale : en cas d'erreur, on trace."""
    try:
        with transaction.atomic():
            return fn(*args, **kwargs)
    except IntegrityError:
        return None  # écriture déjà générée pour cette pièce
    except Exception as exc:  # noqa
        from apps.accounts.audit import log_action
        log_action('erreur_comptable', 'comptabilite', details={'fonction': fn.__name__, 'erreur': str(exc)[:300]},
                   niveau='critique')
        return None


def _date(dt):
    return timezone.localtime(dt).date() if dt and hasattr(dt, 'tzinfo') else (dt or timezone.localdate())


# ─── Ventes ───────────────────────────────────────────────────────────────────
def ecriture_vente(vente):
    par_mode = defaultdict(lambda: D0)
    for p in vente.paiements.filter(statut='confirme'):
        par_mode[p.mode] += p.montant
    lignes = [(COMPTE_MODE.get(m, '471'), mt, 0, f'Encaissement {m}', '') for m, mt in par_mode.items()]
    lignes += [('701', 0, vente.total_ht, 'Ventes de marchandises', ''),
               ('4431', 0, vente.total_tva, 'TVA collectée', '')]
    return creer_ecriture('VT', _date(vente.validated_at), f'Vente {vente.numero}', lignes, piece=vente.numero,
                          source_type='vente', source_id=vente.pk, magasin=vente.magasin)


def ecriture_annulation_vente(vente):
    origine = Ecriture.objects.filter(source_type='vente', source_id=str(vente.pk)).first()
    if not origine:
        return None
    lignes = [(l.compte.numero, l.credit, l.debit, f'Annulation — {l.libelle}', l.tiers) for l in origine.lignes.all()]
    return creer_ecriture('VT', timezone.localdate(), f'Annulation vente {vente.numero}', lignes, piece=vente.numero,
                          source_type='vente_annulation', source_id=vente.pk, magasin=vente.magasin)


def ecriture_retour(retour):
    lignes = [('701', retour.montant_ht, 0, 'Retour marchandises', ''),
              ('4431', retour.montant_tva, 0, 'TVA sur retour', ''),
              (COMPTE_MODE.get(retour.mode_remboursement, '571'), 0, retour.montant_rembourse, 'Remboursement client', '')]
    return creer_ecriture('VT', timezone.localdate(), f'Retour {retour.reference} / {retour.vente.numero}', lignes,
                          piece=retour.reference, source_type='retour', source_id=retour.pk, magasin=retour.vente.magasin)


def ecriture_ecart_caisse(session):
    ecart = dec(session.ecart_especes)
    if ecart == 0:
        return None
    if ecart < 0:
        lignes = [('6588', -ecart, 0, 'Manquant de caisse', str(session.caissier)), ('571', 0, -ecart, 'Manquant', '')]
    else:
        lignes = [('571', ecart, 0, 'Excédent de caisse', ''), ('758', 0, ecart, 'Excédent de caisse', '')]
    return creer_ecriture('CA', _date(session.fermeture_at), f'Écart de caisse {session.reference}', lignes,
                          piece=session.reference, source_type='ecart_caisse', source_id=session.pk,
                          magasin=session.magasin)


# ─── Achats ───────────────────────────────────────────────────────────────────
def ecriture_facture_fournisseur(f):
    lignes = [('601', f.montant_ht, 0, 'Achats de marchandises', str(f.fournisseur)),
              ('4452', f.montant_tva, 0, 'TVA déductible', ''),
              ('401', 0, f.montant_ttc, f'Facture {f.numero_fournisseur or f.reference}', str(f.fournisseur))]
    return creer_ecriture('AC', f.date_facture, f'Facture {f.reference} — {f.fournisseur}', lignes, piece=f.reference,
                          source_type='facture_fournisseur', source_id=f.pk, magasin=f.magasin)


def ecriture_reglement_fournisseur(r):
    ct = compte_tresorerie(r.compte)
    code_j = 'CA' if r.compte.type == 'caisse' else 'MM' if r.compte.type == 'mobile_money' else 'BQ'
    lignes = [('401', r.montant, 0, f'Règlement {r.facture.reference}', str(r.facture.fournisseur)),
              (ct, 0, r.montant, f'Règlement {r.facture.fournisseur}', '')]
    r.refresh_from_db()
    return creer_ecriture(code_j, r.date,
                          f'Règlement {r.reference} — {r.facture.fournisseur}', lignes, piece=r.reference,
                          source_type='reglement_fournisseur', source_id=r.pk)


# ─── Trésorerie ───────────────────────────────────────────────────────────────
def ecriture_depense(d):
    ct = compte_tresorerie(d.compte)
    code_j = 'CA' if d.compte.type == 'caisse' else 'BQ'
    lignes = [(COMPTE_DEPENSE.get(d.categorie, '658'), d.montant, 0, d.libelle, d.beneficiaire),
              (ct, 0, d.montant, d.libelle, '')]
    return creer_ecriture(code_j, d.date, f'Dépense {d.reference} — {d.libelle}', lignes, piece=d.reference,
                          source_type='depense', source_id=d.pk, magasin=d.magasin)


def ecriture_transfert(sortie, entree, frais=D0):
    """Dépôt en banque, retrait, transfert interne : destination (net) + frais = source (brut)."""
    src, dst = compte_tresorerie(sortie.compte), compte_tresorerie(entree.compte)
    lignes = [(dst, entree.montant, 0, entree.libelle, ''), ('631', frais, 0, 'Frais', ''),
              (src, 0, sortie.montant, sortie.libelle, '')]
    return creer_ecriture('OD', sortie.date, sortie.libelle, lignes, piece=sortie.reference,
                          source_type='transfert', source_id=sortie.pk)


def ecriture_mouvement_tresorerie(m):
    """Mouvements saisis manuellement (apport, avance, retrait personnel, autres)."""
    ct = compte_tresorerie(m.compte)
    contrepartie = {'apport': '101', 'avance': '421', 'remboursement': '411', 'frais': '631',
                    'depense': '658'}.get(m.categorie, '758' if m.type == 'entree' else '658')
    code_j = 'CA' if m.compte.type == 'caisse' else 'MM' if m.compte.type == 'mobile_money' else 'BQ'
    if m.type == 'entree':
        lignes = [(ct, m.montant, 0, m.libelle, m.tiers), (contrepartie, 0, m.montant, m.libelle, m.tiers)]
    else:
        lignes = [(contrepartie, m.montant, 0, m.libelle, m.tiers), (ct, 0, m.montant, m.libelle, m.tiers)]
    return creer_ecriture(code_j, m.date, m.libelle, lignes, piece=m.reference, source_type='mouvement_tresorerie',
                          source_id=m.pk)


def ecriture_reversement(rev):
    """Reversement Mobile Money vers la banque : banque (net) + frais = monnaie électronique (brut)."""
    src = COMPTE_MODE.get(rev.operateur.code, '5521')
    dst = compte_tresorerie(rev.compte_destination) if rev.compte_destination_id else '521'
    lignes = [(dst, rev.montant_net, 0, 'Reversement opérateur', rev.operateur.nom),
              ('631', rev.frais, 0, 'Frais opérateur', rev.operateur.nom),
              (src, 0, rev.montant_brut, f'Reversement {rev.operateur.nom}', '')]
    return creer_ecriture('MM', rev.date, f'Reversement {rev.reference} — {rev.operateur.nom}', lignes,
                          piece=rev.reference, source_type='reversement_momo', source_id=rev.pk)


# ─── Logistique ───────────────────────────────────────────────────────────────
def ecriture_perte(p):
    """Perte / casse validée : charge (6588) contre variation des stocks (6031)."""
    valeur = p.quantite * p.cout_unitaire
    lignes = [('6588', valeur, 0, f'Perte {p.get_motif_display()} — {p.produit}', ''),
              ('6031', 0, valeur, 'Variation des stocks de marchandises', '')]
    return creer_ecriture('OD', _date(p.valide_at), f'Perte {p.reference}', lignes, piece=p.reference,
                          source_type='perte', source_id=p.pk, magasin=p.magasin)


def ecriture_retour_fournisseur(r):
    """Retour fournisseur avec avoir : diminue la dette fournisseur (401) et les achats (601)."""
    lignes = [('401', r.montant_total, 0, f'Avoir {r.numero_avoir or r.reference}', str(r.fournisseur)),
              ('601', 0, r.montant_total, 'Retour de marchandises au fournisseur', str(r.fournisseur))]
    return creer_ecriture('AC', timezone.localdate(), f'Retour fournisseur {r.reference}', lignes, piece=r.reference,
                          source_type='retour_fournisseur', source_id=r.pk, magasin=r.magasin)
