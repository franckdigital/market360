"""Test de fumée de bout en bout (DB_ENGINE=sqlite python smoke_test.py) — à lancer après init_market360 --demo."""
import os
import sys

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django  # noqa

django.setup()
from django.test import Client  # noqa
from django.test.utils import setup_test_environment  # noqa

setup_test_environment()
from django.conf import settings  # noqa

settings.ALLOWED_HOSTS = ['*']
ERR = []


def check(label, resp, expect=(200, 201)):
    ok = resp.status_code in (expect if isinstance(expect, tuple) else (expect,))
    print(f"{'OK ' if ok else 'ERR'} {resp.status_code} {label}")
    if not ok:
        ERR.append(label)
        print('    ', resp.content[:600])
    try:
        return resp.json()
    except Exception:  # noqa
        return None


c = Client()


def login(u):
    r = c.post('/api/auth/login/', {'login': u, 'password': 'Market360@2026'}, content_type='application/json')
    d = check(f'login {u}', r)
    return {'HTTP_AUTHORIZATION': f"Bearer {d['access']}"}


A = login('admin')
get = lambda url, h=A: c.get(url, **h)  # noqa
post = lambda url, data=None, h=A: c.post(url, data or {}, content_type='application/json', **h)  # noqa

check('me', get('/api/auth/me/'))
check('dashboard', get('/api/reporting/dashboard/'))
check('bi', get('/api/reporting/bi/'))
check('notifications', get('/api/reporting/notifications/'))
check('anomalies', get('/api/reporting/anomalies/'))
check('previsions', get('/api/reporting/previsions/'))
check('reappro', get('/api/reporting/reapprovisionnement/'))
check('rapport ventes xlsx', get('/api/reporting/rapport-ventes/?fmt=xlsx'))
check('rapport ventes pdf', get('/api/reporting/rapport-ventes/?fmt=pdf'))
for q in ["Quel est le chiffre d'affaires d'hier ?", 'Top 5 des produits ce mois', 'Quels produits risquent la rupture ?',
          'Répartition des paiements cette semaine', 'stock du riz parfumé', 'compare les ventes de cette semaine',
          'marge du mois dernier', 'performance des caissiers hier', 'produits périmés', 'solde de trésorerie']:
    d = check(f'assistant: {q}', post('/api/reporting/assistant/', {'question': q}))
    if d:
        print('     →', d['reponse'][:140].replace('\n', ' | '))
check('produits', get('/api/catalogue/produits/'))
check('export produits xlsx', get('/api/catalogue/produits/export/?fmt=xlsx'))
prods = get('/api/catalogue/produits/catalogue_pos/').json()
prods = prods if isinstance(prods, list) else prods.get('results', prods.get('produits', []))
print('     catalogue POS:', len(prods))
p1, p2 = prods[0], prods[3]
code = p1['code_barre_principal']
check('lookup barcode', get(f'/api/catalogue/produits/lookup/?code={code}'))
check('stocks', get('/api/stocks/stocks/'))
check('stocks alertes', get('/api/stocks/stocks/alertes/'))
check('tresorerie tableau', get('/api/tresorerie/tableau-bord/'))
check('compta balance', get('/api/comptabilite/balance/'))
check('rh tableau', get('/api/rh/tableau-bord/'))
check('rh perf', get('/api/rh/performances/'))
check('logistique tableau', get('/api/logistique/tableau-bord/'))
check('audit', get('/api/auth/audit/'))

# ── Caisse : caissier ──
K = login('caissier1')
cur = c.get('/api/ventes/sessions/courante/', **K)
d = check('session courante', cur, (200, 404))
sess = d.get('id') if d and d.get('id') else None
if not sess:
    caisses = get('/api/organisation/caisses/').json()
    caisses = caisses.get('results', caisses)
    libre = [x for x in caisses if not x.get('session_ouverte')]
    d = check('ouvrir session', post('/api/ventes/sessions/ouvrir/', {'caisse': libre[0]['id'], 'fond_initial': 20000}, K))
    sess = d['id']
lignes = [{'produit': p1['id'], 'quantite': 2}, {'produit': p2['id'], 'quantite': 1}]
d = check('calculer panier', post('/api/ventes/ventes/calculer/', {'session': sess, 'lignes': lignes}, K))
total = d['total_ttc']
print('     total', total)
d = check('checkout espèces', post('/api/ventes/ventes/checkout/', {
    'session': sess, 'lignes': lignes, 'paiements': [{'mode': 'especes', 'montant_recu': total + 1000}]}, K))
print('     vente', d.get('numero'), d.get('statut'), 'monnaie', d.get('monnaie_rendue'))
check('ticket', c.get(f"/api/ventes/ventes/{d['id']}/ticket/", **K))
check('paiement insuffisant (400)', post('/api/ventes/ventes/checkout/', {
    'session': sess, 'lignes': lignes, 'paiements': [{'mode': 'especes', 'montant_recu': 100}]}, K), 400)
d = check('checkout mixte espèces + Orange Money', post('/api/ventes/ventes/checkout/', {
    'session': sess, 'lignes': lignes, 'paiements': [{'mode': 'orange_money', 'montant': 1000, 'telephone': '0707000000'},
                                                     {'mode': 'especes', 'montant_recu': total}]}, K))
vid = d['id']
print('     statut', d.get('statut'))
st = check('statut paiement', c.get(f'/api/ventes/ventes/{vid}/statut_paiement/', **K))
tx = [p for p in st.get('paiements', []) if p.get('transaction')] if st else []
txid = tx[0]['transaction'] if tx else None
if isinstance(txid, dict):
    txid = txid['id']
if txid:
    check('simuler confirmation MoMo', post(f'/api/paiements/transactions/{txid}/simuler/'))
    d = c.get(f'/api/ventes/ventes/{vid}/statut_paiement/', **K).json()
    print('     après confirmation :', d.get('statut'))
    check('simuler 2e fois (idempotent)', post(f'/api/paiements/transactions/{txid}/simuler/'), (200, 400))
check('hors ligne momo refusé (400)', post('/api/ventes/ventes/checkout/', {
    'session': sess, 'lignes': lignes, 'hors_ligne': True,
    'paiements': [{'mode': 'wave', 'montant': total}]}, K), 400)
d = check('sync hors ligne espèces', post('/api/ventes/ventes/checkout/', {
    'session': sess, 'lignes': lignes, 'hors_ligne': True, 'client_uuid': '7a3f6a52-6f5e-4b55-9d1c-111111111111',
    'paiements': [{'mode': 'especes', 'montant_recu': total}]}, K))
d2 = check('sync idempotente', post('/api/ventes/ventes/checkout/', {
    'session': sess, 'lignes': lignes, 'hors_ligne': True, 'client_uuid': '7a3f6a52-6f5e-4b55-9d1c-111111111111',
    'paiements': [{'mode': 'especes', 'montant_recu': total}]}, K))
print('     même vente :', d.get('id') == d2.get('id'))
check('scan session', post('/api/ventes/scan-sessions/', {}, K))
rap = check('rapport session', c.get(f'/api/ventes/sessions/{sess}/rapport/', **K))
esp = rap.get('especes_theoriques') if rap else 0
check('fermer session', post(f'/api/ventes/sessions/{sess}/fermer/', {'especes_comptees': float(esp or 0) - 500,
                                                                       'justification': 'Erreur de rendu monnaie'}, K))
check('valider clôture (directeur)', post(f'/api/ventes/sessions/{sess}/valider_cloture/', {}, login('directeur')))
check('vente sur session clôturée refusée', post('/api/ventes/ventes/checkout/', {
    'session': sess, 'lignes': lignes, 'paiements': [{'mode': 'especes', 'montant_recu': total}]}, K), (400, 403))

# ── E-commerce ──
pub = Client()
b = check('boutique publique', pub.get('/api/ecommerce/public/boutique/'))
pid = [x for x in b['produits'] if x['stock'] >= 5][0]['id']
d = check('commander (public, wave)', pub.post('/api/ecommerce/public/commander/', {
    'nom_client': 'Test Client', 'telephone': '0700000001', 'mode_livraison': 'livraison', 'adresse_livraison': 'Riviera 3',
    'mode_paiement': 'wave', 'lignes': [{'produit': pid, 'quantite': 2}]}, content_type='application/json'))
num = d['numero']
check('suivi', pub.get(f'/api/ecommerce/public/suivi/{num}/?telephone=0700000001'))
check('simuler paiement commande', pub.post(f'/api/ecommerce/public/suivi/{num}/simuler-paiement/',
                                            {'telephone': '0700000001'}, content_type='application/json'))
cmd_id = d['id']
for s in ['en_preparation', 'prete', 'livree']:
    d = check(f'commande → {s}', post(f'/api/ecommerce/commandes/{cmd_id}/statut/', {'statut': s}))
print('     vente générée :', d.get('vente_numero'))

# ── Logistique ──
d = check('déclarer perte', post('/api/logistique/pertes/', {'produit': p1['id'], 'quantite': 1, 'motif': 'casse'}))
check('valider perte', post(f"/api/logistique/pertes/{d['id']}/valider/"))
check('écritures comptables', get('/api/comptabilite/ecritures/'))
check('compte de résultat', get('/api/comptabilite/compte-resultat/'))
check('sauvegarde (sqlite)', post('/api/reporting/sauvegardes/'))
print('\n', 'ÉCHECS :' if ERR else 'TOUT EST VERT ✔', ERR)
sys.exit(1 if ERR else 0)
