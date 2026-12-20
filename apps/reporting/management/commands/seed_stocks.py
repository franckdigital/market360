"""
Seed « Stocks & achats » : complète les données manquantes des modules Produits, Stocks, Achats et Logistique.

Toutes les opérations passent par l'API (mêmes règles métier que l'application) : les stocks, lots,
mouvements, écritures comptables et règlements restent cohérents.

    python manage.py seed_stocks

Prérequis : base déjà alimentée (seed_market360 ou init_market360 --demo).
La commande refuse de tourner si des bons de commande existent déjà (pour ne pas dupliquer).
"""
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.test.utils import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.achats.models import BonCommande, FactureFournisseur, Fournisseur, Reception
from apps.catalogue.models import Categorie, Produit
from apps.logistique.models import Emplacement, Livraison, Perte, RetourFournisseur, Transporteur
from apps.organisation.models import Magasin
from apps.stocks.models import Inventaire, Lot, Stock, Transfert
from apps.tresorerie.models import CompteTresorerie

# Catégorie principale -> (code, [(sous-catégorie, code, [codes produits])])
ARBORESCENCE = {
    'Épicerie': ('EPI', [
        ('Riz & céréales', 'EPI-RIZ', ['PRD-00001', 'PRD-00002', 'PRD-00006', 'PRD-00011']),
        ('Huiles & condiments', 'EPI-HUI', ['PRD-00003', 'PRD-00004', 'PRD-00007', 'PRD-00010']),
        ('Petit-déjeuner', 'EPI-PDJ', ['PRD-00005', 'PRD-00008', 'PRD-00009']),
    ]),
    'Boissons': ('BOI', [
        ('Eaux', 'BOI-EAU', ['PRD-00012', 'PRD-00013']),
        ('Jus & sodas', 'BOI-JUS', ['PRD-00014', 'PRD-00015', 'PRD-00016']),
        ('Bières', 'BOI-BIE', ['PRD-00017']),
    ]),
    'Produits frais': ('FRA', [
        ('Produits laitiers', 'FRA-LAI', ['PRD-00018', 'PRD-00019', 'PRD-00020']),
        ('Œufs', 'FRA-OEU', ['PRD-00021']),
    ]),
    'Fruits & légumes': ('FEL', [
        ('Légumes', 'FEL-LEG', ['PRD-00022', 'PRD-00023', 'PRD-00024']),
        ('Fruits', 'FEL-FRU', ['PRD-00025']),
    ]),
    'Boucherie': ('BOU', [
        ('Viandes', 'BOU-VIA', ['PRD-00026', 'PRD-00027']),
        ('Poissonnerie', 'BOU-POI', ['PRD-00028']),
    ]),
    'Hygiène & beauté': ('HYG', [
        ('Soins du corps', 'HYG-SOI', ['PRD-00029', 'PRD-00030', 'PRD-00031']),
        ('Papier & ouate', 'HYG-PAP', ['PRD-00032']),
    ]),
    'Entretien': ('ENT', [
        ('Lessive', 'ENT-LES', ['PRD-00033']),
        ('Nettoyants ménagers', 'ENT-NET', ['PRD-00034', 'PRD-00035']),
    ]),
    'Bébé': ('BEB', [
        ('Change bébé', 'BEB-CHA', ['PRD-00036']),
        ('Alimentation bébé', 'BEB-ALI', ['PRD-00037']),
    ]),
    'Boulangerie': ('BLG', [
        ('Pains', 'BLG-PAI', ['PRD-00038', 'PRD-00039']),
        ('Viennoiseries', 'BLG-VIE', ['PRD-00040']),
    ]),
}

NOUVEAUX_FOURNISSEURS = [
    {'code': 'FRS-006', 'raison_sociale': "Boucherie Moderne d'Abidjan", 'contact_nom': 'Moussa Traoré',
     'telephone': '+225 07 08 11 22 33', 'email': 'commandes@boucherie-moderne.ci', 'ville': 'Abidjan',
     'adresse': 'Marché de Port-Bouët, Abidjan', 'delai_livraison_jours': 1, 'delai_paiement_jours': 15,
     'conditions_paiement': '15 jours net', 'produits': ['PRD-00026', 'PRD-00027', 'PRD-00028']},
    {'code': 'FRS-007', 'raison_sociale': 'Boulangerie Le Fournil Doré', 'contact_nom': 'Awa Koné',
     'telephone': '+225 05 44 55 66 77', 'email': 'contact@fournil-dore.ci', 'ville': 'Abidjan',
     'adresse': 'Riviera 2, Cocody', 'delai_livraison_jours': 1, 'delai_paiement_jours': 7,
     'conditions_paiement': 'Hebdomadaire', 'produits': ['PRD-00038', 'PRD-00039', 'PRD-00040']},
]
# Produits sans fournisseur principal rattachés à un fournisseur existant
RATTACHEMENTS = {'FRS-001': ['PRD-00036', 'PRD-00037'], 'FRS-005': ['PRD-00033', 'PRD-00034', 'PRD-00035']}

TRANSPORTEURS = [
    {'nom': 'Flotte Market360 — Camion 1', 'type': 'interne', 'telephone': '+225 07 00 00 01 01',
     'immatriculation': '4512 HJ 01', 'chauffeur': 'Yao Kouassi'},
    {'nom': 'Flotte Market360 — Tricycle', 'type': 'interne', 'telephone': '+225 07 00 00 01 02',
     'immatriculation': '1187 KL 01', 'chauffeur': 'Ibrahim Coulibaly'},
    {'nom': 'Express Livraison CI', 'type': 'externe', 'telephone': '+225 27 22 40 50 60',
     'immatriculation': '', 'chauffeur': ''},
    {'nom': 'Yango Delivery', 'type': 'externe', 'telephone': '+225 27 22 99 88 77',
     'immatriculation': '', 'chauffeur': ''},
]


class SeedError(Exception):
    pass


class Command(BaseCommand):
    help = "Alimente les modules Stocks, Achats et Logistique (commandes, réceptions, factures, transferts…)."

    def add_arguments(self, parser):
        parser.add_argument('--categories-seulement', action='store_true',
                            help="Ne fait que les codes / sous-catégories / fournisseurs principaux.")

    # ───────────────────────── utilitaires ─────────────────────────
    def api(self, user, method, url, data=None, ok=(200, 201, 204)):
        """Appel API en tant que `user` ; repli sur admin si l'utilisateur n'a pas le droit / la visibilité."""
        self.client.force_authenticate(user)
        r = getattr(self.client, method)(f'/api/{url}', data, format='json')
        if r.status_code in (403, 404) and user != self.admin:
            return self.api(self.admin, method, url, data, ok)
        if r.status_code not in ok:
            raise SeedError(f'{method.upper()} /api/{url} → {r.status_code} : {getattr(r, "data", r.content)!r:.500}')
        return r.data if r.status_code != 204 else None

    def log(self, msg):
        self.stdout.write(f'  • {msg}')

    @staticmethod
    def jours(n):
        return timezone.localdate() + timedelta(days=n)

    def p(self, code):
        return self.produits[code]

    # ───────────────────────── point d'entrée ─────────────────────────
    def handle(self, *args, **opts):
        self.produits = {p.code: p for p in Produit.objects.all()}
        if not self.produits:
            raise CommandError("Aucun produit : chargez d'abord la base (seed_market360 ou init_market360 --demo).")
        self.stdout.write(self.style.MIGRATE_HEADING('Catégories & fournisseurs'))
        self.categories()
        self.fournisseurs()
        if opts['categories_seulement']:
            return
        if BonCommande.objects.exists():
            raise CommandError("Des bons de commande existent déjà : seed des flux ignoré pour éviter les doublons "
                               "(catégories et fournisseurs ont été complétés).")

        self.admin = User.objects.filter(is_superuser=True).order_by('id').first()
        if not self.admin:
            raise CommandError('Aucun super-utilisateur.')
        get = lambda u: User.objects.filter(username=u).first() or self.admin  # noqa: E731
        self.directeur, self.stock, self.comptable = get('directeur'), get('stock'), get('comptable')
        self.cocody = Magasin.objects.filter(code='CCY').first() or self.admin.magasin
        self.yopougon = Magasin.objects.filter(code='YOP').first()
        self.entrepot = Magasin.objects.filter(code='ENT').first()
        self.banque = CompteTresorerie.objects.filter(type='banque').first() or CompteTresorerie.objects.first()
        self.caisse = CompteTresorerie.objects.filter(type='caisse').first() or self.banque
        self.client = APIClient()

        # Les appels internes passent par le client de test (hôte « testserver »).
        with override_settings(ALLOWED_HOSTS=['*']), transaction.atomic():
            for titre, etape in [('Emplacements & transporteurs', self.logistique_ref),
                                 ('Commandes, réceptions & factures', self.achats),
                                 ('Entrepôt & transferts', self.transferts),
                                 ('Inventaires', self.inventaires),
                                 ('Pertes', self.pertes),
                                 ('Retours fournisseurs', self.retours),
                                 ('Livraisons', self.livraisons)]:
                self.stdout.write(self.style.MIGRATE_HEADING(titre))
                try:
                    etape()
                except SeedError as e:
                    raise CommandError(f'{titre} : {e}')
        self.stdout.write(self.style.SUCCESS(
            f'Seed stocks terminé : {BonCommande.objects.count()} commandes, {Reception.objects.count()} réceptions, '
            f'{FactureFournisseur.objects.count()} factures, {Transfert.objects.count()} transferts, '
            f'{Inventaire.objects.count()} inventaires, {Perte.objects.count()} pertes, '
            f'{RetourFournisseur.objects.count()} retours, {Livraison.objects.count()} livraisons.'))

    # ───────────────────────── catalogue ─────────────────────────
    def categories(self):
        n_sous = 0
        for nom, (code, sous) in ARBORESCENCE.items():
            parent = Categorie.objects.filter(nom=nom, parent__isnull=True).first()
            if not parent:
                continue
            if not parent.code:
                parent.code = code
                parent.save(update_fields=['code'])
            for ordre, (snom, scode, prods) in enumerate(sous):
                enfant, cree = Categorie.objects.get_or_create(
                    nom=snom, parent=parent,
                    defaults={'code': scode, 'couleur': parent.couleur, 'icone': parent.icone, 'ordre': ordre})
                n_sous += cree
                Produit.objects.filter(code__in=prods, categorie=parent).update(categorie=enfant)
        self.log(f'{Categorie.objects.exclude(code="").count()} catégories codifiées, {n_sous} sous-catégories créées')

    def fournisseurs(self):
        for f in NOUVEAUX_FOURNISSEURS:
            data = {k: v for k, v in f.items() if k != 'produits'}
            obj, cree = Fournisseur.objects.get_or_create(code=data.pop('code'), defaults=data)
            Produit.objects.filter(code__in=f['produits'], fournisseur_principal__isnull=True) \
                .update(fournisseur_principal=obj)
            if cree:
                self.log(f'Fournisseur créé : {obj.raison_sociale}')
        for code, prods in RATTACHEMENTS.items():
            fr = Fournisseur.objects.filter(code=code).first()
            if fr:
                Produit.objects.filter(code__in=prods, fournisseur_principal__isnull=True) \
                    .update(fournisseur_principal=fr)
        self.produits = {p.code: p for p in Produit.objects.select_related('fournisseur_principal')}
        self.log(f'{Produit.objects.filter(fournisseur_principal__isnull=True).count()} produit(s) sans fournisseur')

    # ───────────────────────── logistique : référentiels ─────────────────────────
    def logistique_ref(self):
        codes = sorted({p.emplacement for p in self.produits.values() if p.emplacement})
        for c in codes:
            rayon = int(c[1:3]) if c[1:3].isdigit() else 0
            zone = 'Frais' if rayon in (7, 8, 9, 10) else ('Liquides' if rayon in (1, 2, 3) else 'Sec')
            self.api(self.stock, 'post', 'logistique/emplacements/', {
                'magasin': self.cocody.id, 'code': c, 'libelle': f'Rayon {rayon:02d} — étagère {c[-1]}',
                'type': 'rayon', 'zone': zone, 'capacite': 120})
        extra = [(self.cocody, 'RES-01', 'Réserve sèche', 'reserve', 'Arrière-boutique', 800),
                 (self.cocody, 'CF-01', 'Chambre froide positive', 'chambre_froide', 'Frais', 300),
                 (self.cocody, 'QUAI-01', 'Quai de réception', 'quai', 'Réception', None)]
        if self.yopougon:
            extra += [(self.yopougon, 'R01', 'Rayon épicerie', 'rayon', 'Sec', 200),
                      (self.yopougon, 'R02', 'Rayon boissons', 'rayon', 'Liquides', 200),
                      (self.yopougon, 'RES-01', 'Réserve', 'reserve', 'Arrière-boutique', 500)]
        if self.entrepot:
            extra += [(self.entrepot, f'A{i:02d}', f'Allée {i:02d}', 'entrepot', 'Stockage', 2000) for i in range(1, 5)]
            extra += [(self.entrepot, 'QUAI-A', 'Quai A — déchargement', 'quai', 'Réception', None),
                      (self.entrepot, 'CF-E1', 'Chambre froide entrepôt', 'chambre_froide', 'Frais', 1500)]
        for mag, code, lib, typ, zone, cap in extra:
            self.api(self.stock, 'post', 'logistique/emplacements/', {
                'magasin': mag.id, 'code': code, 'libelle': lib, 'type': typ, 'zone': zone, 'capacite': cap})
        for t in TRANSPORTEURS:
            self.api(self.admin, 'post', 'logistique/transporteurs/', t)
        self.log(f'{Emplacement.objects.count()} emplacements, {Transporteur.objects.count()} transporteurs')

    # ───────────────────────── achats ─────────────────────────
    def commande(self, magasin, fournisseur_code, lignes, statut, jours_avant=0, obs=''):
        """Crée un bon de commande et l'amène au statut demandé."""
        fr = Fournisseur.objects.get(code=fournisseur_code)
        bc = self.api(self.admin, 'post', 'achats/commandes/', {
            'fournisseur': fr.id, 'magasin': magasin.id, 'observations': obs,
            'date_livraison_prevue': str(self.jours(-jours_avant + fr.delai_livraison_jours)),
            'lignes': [{'produit': self.p(c).id, 'quantite': q, 'prix_unitaire': str(self.p(c).prix_achat)}
                       for c, q in lignes]})
        pk = bc['id']
        chemin = {'brouillon': [], 'a_valider': ['soumettre'], 'rejete': ['soumettre'],
                  'valide': ['soumettre', 'valider'], 'envoye': ['soumettre', 'valider', 'envoyer'],
                  'annule': ['soumettre', 'valider']}[statut]
        for act in chemin:
            self.api(self.directeur if act == 'valider' else self.admin, 'post', f'achats/commandes/{pk}/{act}/')
        if statut == 'rejete':
            self.api(self.directeur, 'post', f'achats/commandes/{pk}/rejeter/',
                     {'motif': 'Prix supérieurs au dernier tarif négocié'})
        if statut == 'annule':
            self.api(self.directeur, 'post', f'achats/commandes/{pk}/annuler/',
                     {'motif': 'Fournisseur en rupture, commande reportée'})
        d = timezone.now() - timedelta(days=jours_avant)
        BonCommande.objects.filter(pk=pk).update(created_at=d, date_commande=d.date() if statut not in (
            'brouillon', 'a_valider', 'rejete') else None)
        return pk

    def receptionner(self, bc_id, taux=1.0, endommage=None, valider=True, bl=''):
        """Ouvre la réception d'une commande, saisit les quantités (lots / péremption) et la valide."""
        rec = self.api(self.stock, 'post', f'achats/commandes/{bc_id}/receptionner/')
        for i, l in enumerate(rec['lignes']):
            prod = Produit.objects.get(pk=l['produit'])
            q = round(float(l['quantite_commandee']) * taux)
            data = {'quantite_recue': q}
            if prod.gere_peremption:
                data['numero_lot'] = f'L{timezone.localdate():%y%m}-{prod.id:03d}{i}'
                data['date_peremption'] = str(self.jours(5 if prod.categorie and prod.categorie.parent and
                                                         prod.categorie.parent.code in ('FRA', 'FEL', 'BOU', 'BLG')
                                                         else 120))
            if endommage and prod.code == endommage[0]:
                data['quantite_endommagee'] = endommage[1]
                data['observation'] = 'Colis écrasés à la livraison'
            self.api(self.stock, 'patch', f'achats/receptions/{rec["id"]}/ligne/{l["id"]}/', data)
        self.api(self.admin, 'patch', f'achats/receptions/{rec["id"]}/', {'numero_bl': bl})
        if valider:
            self.api(self.stock, 'post', f'achats/receptions/{rec["id"]}/valider/')
        return rec['id']

    def facturer(self, rec_id, numero, jours_facture, jours_echeance, payer=None, mode='virement'):
        f = self.api(self.admin, 'post', f'achats/receptions/{rec_id}/generer_facture/',
                     {'numero_fournisseur': numero})
        FactureFournisseur.objects.filter(pk=f['id']).update(date_facture=self.jours(jours_facture),
                                                            date_echeance=self.jours(jours_echeance))
        if payer:
            montant = float(f['montant_ttc']) if payer == 'total' else round(float(f['montant_ttc']) * payer)
            self.api(self.comptable, 'post', f'achats/factures/{f["id"]}/regler/', {
                'montant': montant, 'compte': (self.caisse if mode == 'especes' else self.banque).id,
                'mode': mode, 'date': str(self.jours(jours_facture + 2)),
                'reference_paiement': f'VIR-{numero}' if mode == 'virement' else ''})
        return f['id']

    def achats(self):
        m = self.cocody
        # 1. Commande complète, livrée, facturée et payée (il y a 20 jours)
        bc = self.commande(m, 'FRS-001', [('PRD-00001', 40), ('PRD-00003', 36), ('PRD-00005', 50),
                                          ('PRD-00006', 80), ('PRD-00007', 48)], 'envoye', 20)
        rec = self.receptionner(bc, bl='BL-SID-24581')
        self.facturer(rec, 'SID-F-2026-1182', -18, -3, payer='total')
        # 2. Boissons : livrée, facture partiellement payée, échéance dans 5 jours
        bc = self.commande(m, 'FRS-002', [('PRD-00012', 120), ('PRD-00013', 30), ('PRD-00015', 96),
                                          ('PRD-00017', 72), ('PRD-00014', 24)], 'envoye', 12)
        rec = self.receptionner(bc, endommage=('PRD-00013', 2), bl='BL-BCI-8812')
        self.facturer(rec, 'BCI-2026-4410', -10, 5, payer=0.4)
        # 3. Laiterie : livraison partielle, facture non payée, échéance dans 20 jours
        bc = self.commande(m, 'FRS-003', [('PRD-00018', 30), ('PRD-00019', 24), ('PRD-00020', 20),
                                          ('PRD-00021', 15)], 'envoye', 6)
        rec = self.receptionner(bc, taux=0.6, bl='BL-LAB-3307')
        self.facturer(rec, 'LAB-F-0915', -5, 20)
        # 4. Hygiène : livrée, facture ÉCHUE non payée
        bc = self.commande(m, 'FRS-005', [('PRD-00029', 60), ('PRD-00030', 40), ('PRD-00032', 30),
                                          ('PRD-00033', 24), ('PRD-00034', 30)], 'envoye', 45)
        rec = self.receptionner(bc, bl='BL-HPC-7741')
        self.facturer(rec, 'HPC-26-0331', -43, -13)
        # 5. Maraîcher : livrée, payée en espèces
        bc = self.commande(m, 'FRS-004', [('PRD-00022', 40), ('PRD-00023', 50), ('PRD-00024', 60),
                                          ('PRD-00025', 30)], 'envoye', 3)
        rec = self.receptionner(bc, bl='BL-CMB-0412')
        self.facturer(rec, 'CMB-118', -2, 12, payer='total', mode='especes')
        # 6. Boucherie : livrée, facture sous 7 jours
        bc = self.commande(m, 'FRS-006', [('PRD-00026', 25), ('PRD-00027', 20), ('PRD-00028', 30)], 'envoye', 2)
        rec = self.receptionner(bc, bl='BL-BMA-2290')
        self.facturer(rec, 'BMA-2026-077', -1, 3)
        # 7. Réception en cours (scan en cours au quai)
        bc = self.commande(m, 'FRS-007', [('PRD-00038', 200), ('PRD-00039', 40), ('PRD-00040', 120)], 'envoye', 0)
        self.receptionner(bc, taux=0.5, valider=False, bl='BL-FD-5521')
        # 8. Autres statuts du circuit d'achat
        self.commande(m, 'FRS-001', [('PRD-00002', 10), ('PRD-00004', 12), ('PRD-00009', 12), ('PRD-00010', 20)],
                      'envoye', 1, 'Livraison prévue en fin de semaine')
        self.commande(m, 'FRS-002', [('PRD-00016', 60), ('PRD-00015', 48)], 'valide', 1)
        self.commande(m, 'FRS-005', [('PRD-00031', 24), ('PRD-00035', 24)], 'a_valider', 0,
                      'Réassort rayon hygiène avant les fêtes')
        self.commande(m, 'FRS-001', [('PRD-00036', 20), ('PRD-00037', 15)], 'brouillon', 0,
                      'Demande du rayon bébé')
        self.commande(m, 'FRS-003', [('PRD-00018', 80)], 'rejete', 8)
        self.commande(m, 'FRS-004', [('PRD-00025', 50)], 'annule', 15)
        self.log(f'{BonCommande.objects.count()} commandes, {Reception.objects.count()} réceptions, '
                 f'{FactureFournisseur.objects.count()} factures')

    # ───────────────────────── entrepôt & transferts ─────────────────────────
    def transferts(self):
        if not self.entrepot:
            self.log('Pas d\'entrepôt : étape ignorée')
            return
        # Approvisionnement de l'entrepôt central
        bc = self.commande(self.entrepot, 'FRS-001', [('PRD-00001', 200), ('PRD-00002', 60), ('PRD-00003', 150),
                                                      ('PRD-00005', 200), ('PRD-00006', 300), ('PRD-00008', 120)],
                           'envoye', 25, 'Approvisionnement entrepôt central')
        rec = self.receptionner(bc, bl='BL-SID-24102')
        self.facturer(rec, 'SID-F-2026-1090', -23, 7, payer=0.5)
        bc = self.commande(self.entrepot, 'FRS-002', [('PRD-00012', 400), ('PRD-00013', 120), ('PRD-00015', 300)],
                           'envoye', 22, 'Approvisionnement entrepôt central')
        rec = self.receptionner(bc, bl='BL-BCI-8650')
        self.facturer(rec, 'BCI-2026-4302', -20, 10, payer='total')

        def transfert(dest, lignes, etape, jours_avant, obs=''):
            t = self.api(self.stock, 'post', 'stocks/transferts/', {
                'magasin_source': self.entrepot.id, 'magasin_destination': dest.id, 'observations': obs,
                'lignes': [{'produit': self.p(c).id, 'quantite': q} for c, q in lignes]})
            if etape in ('expedie', 'recu'):
                self.api(self.stock, 'post', f'stocks/transferts/{t["id"]}/expedier/')
            if etape == 'recu':
                ecart = {str(t['lignes'][0]['id']): t['lignes'][0]['quantite'] - 2} if obs == 'ecart' else {}
                self.api(self.stock, 'post', f'stocks/transferts/{t["id"]}/recevoir/', {'quantites': ecart})
            if etape == 'annule':
                self.api(self.stock, 'post', f'stocks/transferts/{t["id"]}/annuler/')
            Transfert.objects.filter(pk=t['id']).update(created_at=timezone.now() - timedelta(days=jours_avant))
            return t['id']

        self.t_recu = transfert(self.cocody, [('PRD-00001', 30), ('PRD-00006', 60), ('PRD-00012', 80)], 'recu', 10)
        if self.yopougon:
            transfert(self.yopougon, [('PRD-00001', 40), ('PRD-00003', 30), ('PRD-00005', 40), ('PRD-00012', 100),
                                      ('PRD-00015', 60)], 'recu', 8, 'ecart')
            self.t_transit = transfert(self.yopougon, [('PRD-00006', 50), ('PRD-00013', 20), ('PRD-00008', 24)],
                                       'expedie', 0)
            transfert(self.yopougon, [('PRD-00002', 10)], 'annule', 4)
        transfert(self.cocody, [('PRD-00005', 30), ('PRD-00003', 24)], 'brouillon', 0)
        self.log(f'{Transfert.objects.count()} transferts, stock entrepôt : '
                 f'{Stock.objects.filter(magasin=self.entrepot).count()} références')

    # ───────────────────────── inventaires ─────────────────────────
    def inventaires(self):
        cat = lambda code: Categorie.objects.filter(code=code).first()  # noqa: E731
        # 1. Inventaire validé (boissons) avec quelques écarts
        inv = self.api(self.stock, 'post', 'stocks/inventaires/', {
            'magasin': self.cocody.id, 'zone': 'Rayons boissons R01-R06', 'categorie': cat('BOI').id,
            'observations': 'Inventaire tournant mensuel'})
        self.api(self.stock, 'post', f'stocks/inventaires/{inv["id"]}/initialiser/')
        ecarts = {'PRD-00015': -3, 'PRD-00017': -2, 'PRD-00012': 4}
        for l in self.api(self.stock, 'get', f'stocks/inventaires/{inv["id"]}/lignes/'):
            code = Produit.objects.get(pk=l['produit']).code
            q = max(float(l['stock_theorique']) + ecarts.get(code, 0), 0)
            self.api(self.stock, 'patch', f'stocks/inventaires/{inv["id"]}/ligne/{l["id"]}/', {'quantite_comptee': q})
        self.api(self.stock, 'post', f'stocks/inventaires/{inv["id"]}/soumettre/')
        self.api(self.directeur, 'post', f'stocks/inventaires/{inv["id"]}/valider/')
        Inventaire.objects.filter(pk=inv['id']).update(created_at=timezone.now() - timedelta(days=7))
        # 2. Inventaire soumis, en attente de validation (hygiène)
        inv = self.api(self.stock, 'post', 'stocks/inventaires/', {
            'magasin': self.cocody.id, 'zone': 'Rayon hygiène & beauté', 'categorie': cat('HYG').id})
        self.api(self.stock, 'post', f'stocks/inventaires/{inv["id"]}/initialiser/')
        for l in self.api(self.stock, 'get', f'stocks/inventaires/{inv["id"]}/lignes/'):
            code = Produit.objects.get(pk=l['produit']).code
            q = max(float(l['stock_theorique']) - (2 if code == 'PRD-00030' else 0), 0)
            self.api(self.stock, 'patch', f'stocks/inventaires/{inv["id"]}/ligne/{l["id"]}/', {'quantite_comptee': q})
        self.api(self.stock, 'post', f'stocks/inventaires/{inv["id"]}/soumettre/')
        # 3. Inventaire en cours de comptage (épicerie, comptage partiel au scan)
        inv = self.api(self.stock, 'post', 'stocks/inventaires/', {
            'magasin': self.cocody.id, 'zone': 'Allée épicerie R02-R05', 'categorie': cat('EPI').id})
        for code in ('PRD-00001', 'PRD-00003', 'PRD-00006'):
            s = Stock.objects.filter(produit=self.p(code), magasin=self.cocody).first()
            self.api(self.stock, 'post', f'stocks/inventaires/{inv["id"]}/scan/', {
                'produit': self.p(code).id, 'quantite': float(s.quantite if s else 0), 'mode': 'definir'})
        if self.entrepot:
            inv = self.api(self.admin, 'post', 'stocks/inventaires/', {
                'magasin': self.entrepot.id, 'zone': 'Allées A01-A04', 'observations': 'Inventaire annuel'})
            self.api(self.admin, 'post', f'stocks/inventaires/{inv["id"]}/annuler/')
        self.log(f'{Inventaire.objects.count()} inventaires')

    # ───────────────────────── pertes ─────────────────────────
    def pertes(self):
        def perte(code, qte, motif, desc, statut='validee', jours_avant=0, lot=None):
            p = self.api(self.stock, 'post', 'logistique/pertes/', {
                'magasin': self.cocody.id, 'produit': self.p(code).id, 'quantite': qte, 'motif': motif,
                'description': desc, 'lot': lot})
            if statut == 'validee':
                self.api(self.directeur, 'post', f'logistique/pertes/{p["id"]}/valider/')
            elif statut == 'rejetee':
                self.api(self.directeur, 'post', f'logistique/pertes/{p["id"]}/rejeter/')
            Perte.objects.filter(pk=p['id']).update(created_at=timezone.now() - timedelta(days=jours_avant))

        jour = timezone.localdate().day
        a = lambda n: min(n, jour - 1)  # noqa: E731  (reste dans le mois courant)
        perte('PRD-00013', 2, 'casse', 'Pack percé lors de la mise en rayon', jours_avant=a(9))
        perte('PRD-00021', 1, 'casse', 'Plateau tombé en réserve', jours_avant=a(6))
        perte('PRD-00031', 1, 'vol', 'Démarque inconnue constatée à l\'inventaire', jours_avant=a(5))
        perte('PRD-00018', 4, 'chaine_froid', 'Panne de la vitrine réfrigérée nuit du samedi', jours_avant=a(4))
        perte('PRD-00022', 5, 'deterioration', 'Tomates abîmées', jours_avant=a(2))
        for lot in Lot.objects.filter(magasin=self.cocody, date_peremption__lt=timezone.localdate(),
                                      quantite_restante__gt=0).select_related('produit')[:3]:
            perte(lot.produit.code, float(min(lot.quantite_restante, 3)), 'peremption',
                  f'Lot {lot.numero_lot or lot.id} périmé retiré du rayon', jours_avant=a(1), lot=lot.id)
        perte('PRD-00038', 12, 'deterioration', 'Invendus de la veille', statut='declaree')
        perte('PRD-00017', 3, 'casse', 'Bouteilles cassées au déchargement', statut='declaree')
        perte('PRD-00009', 2, 'vol', 'Écart signalé par la caissière', statut='rejetee', jours_avant=a(3))
        self.log(f'{Perte.objects.count()} pertes déclarées')

    # ───────────────────────── retours fournisseurs ─────────────────────────
    def retours(self):
        def retour(fcode, lignes, motif, etape, avoir=''):
            fr = Fournisseur.objects.get(code=fcode)
            rec = Reception.objects.filter(fournisseur=fr, statut='validee', magasin=self.cocody).first()
            r = self.api(self.stock, 'post', 'logistique/retours-fournisseurs/', {
                'fournisseur': fr.id, 'magasin': self.cocody.id, 'reception': rec.id if rec else None,
                'motif': motif, 'lignes': [{'produit': self.p(c).id, 'quantite': q} for c, q in lignes]})
            if etape in ('valide', 'avoir_recu'):
                self.api(self.stock, 'post', f'logistique/retours-fournisseurs/{r["id"]}/valider/')
            if etape == 'avoir_recu':
                self.api(self.admin, 'post', f'logistique/retours-fournisseurs/{r["id"]}/avoir/',
                         {'numero_avoir': avoir})

        retour('FRS-002', [('PRD-00013', 2)], 'Packs endommagés à la réception', 'avoir_recu', 'AV-BCI-0098')
        retour('FRS-003', [('PRD-00019', 3), ('PRD-00020', 2)], 'Date de péremption trop courte', 'valide')
        retour('FRS-005', [('PRD-00034', 4)], 'Bouchons défectueux (fuites)', 'brouillon')
        self.log(f'{RetourFournisseur.objects.count()} retours fournisseurs')

    # ───────────────────────── livraisons ─────────────────────────
    def livraisons(self):
        tr = {t.nom: t.id for t in Transporteur.objects.all()}
        camion, tricycle = tr.get(TRANSPORTEURS[0]['nom']), tr.get(TRANSPORTEURS[1]['nom'])
        express, yango = tr.get(TRANSPORTEURS[2]['nom']), tr.get(TRANSPORTEURS[3]['nom'])
        now = timezone.now().replace(minute=0, second=0, microsecond=0)

        def livraison(typ, dest, tel, adresse, quand, transporteur, cout, etapes=(), transfert=None, obs=''):
            l = self.api(self.stock, 'post', 'logistique/livraisons/', {
                'type': typ, 'magasin': self.cocody.id if typ != 'transfert' else self.entrepot.id,
                'transporteur': transporteur, 'destinataire': dest, 'telephone': tel, 'adresse': adresse,
                'date_prevue': quand.isoformat(), 'cout': cout, 'transfert': transfert, 'observations': obs})
            for s in etapes:
                self.api(self.stock, 'post', f'logistique/livraisons/{l["id"]}/statut/', {'statut': s})
            if 'livree' in etapes:
                Livraison.objects.filter(pk=l['id']).update(date_livraison=quand + timedelta(minutes=40))

        livraison('client', 'Mme Adjoua Konan', '+225 07 58 12 34 56', 'Riviera Palmeraie, rue I 45, Cocody',
                  now - timedelta(days=3), tricycle, 1000, ('en_cours', 'livree'))
        livraison('client', 'M. Serge Yao', '+225 05 06 77 88 99', 'Angré 8e tranche, villa 112',
                  now - timedelta(days=2), yango, 1500, ('en_cours', 'livree'))
        livraison('client', 'Restaurant Chez Tantie', '+225 27 22 41 00 11', 'Rue des Jardins, Deux-Plateaux',
                  now - timedelta(days=1), express, 2500, ('en_cours', 'echec'), obs='Client absent, à replanifier')
        livraison('client', 'M. Koffi N\'Guessan', '+225 07 11 22 33 44', 'Bonoumin, résidence Les Lauriers',
                  now + timedelta(hours=2), tricycle, 1000, ('en_cours',))
        livraison('client', 'Mme Fatou Diabaté', '+225 01 02 03 04 05', 'Riviera 3, cité SIR, villa 8',
                  now + timedelta(hours=4), yango, 1500)
        livraison('client', 'Hôtel Ivoire Résidence', '+225 27 22 48 00 00', 'Boulevard Latrille, Cocody',
                  now + timedelta(days=1), camion, 5000, obs='Commande traiteur fêtes de fin d\'année')
        livraison('client', 'M. Ali Ouattara', '+225 05 55 66 77 88', 'Cocody Danga',
                  now - timedelta(days=1), tricycle, 1000, ('annulee',))
        if self.entrepot:
            livraison('transfert', 'Market360 Cocody', '', 'Market360 Cocody', now - timedelta(days=10), camion, 0,
                      ('en_cours', 'livree'), transfert=getattr(self, 't_recu', None))
            if getattr(self, 't_transit', None):
                livraison('transfert', 'Market360 Yopougon', '', 'Market360 Yopougon, carrefour Siporex',
                          now + timedelta(hours=1), camion, 0, ('en_cours',), transfert=self.t_transit)
            livraison('approvisionnement', 'Market360 Cocody', '', 'Quai de réception Cocody',
                      now + timedelta(days=2), camion, 0, obs='Enlèvement chez SID, zone industrielle de Yopougon')
        self.log(f'{Livraison.objects.count()} livraisons')
