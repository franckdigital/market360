"""
Initialisation de Market360.

  python manage.py init_market360            → données de référence (rôles, admin, magasin, caisses, taxes,
                                               opérateurs Mobile Money, comptes de trésorerie, plan SYSCOHADA)
  python manage.py init_market360 --demo     → + jeu de démonstration (produits, clients, promotions, ventes 45 j)
"""
import random
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

DEMO_PASSWORD = 'Market360@2026'

CATEGORIES = [
    ('Épicerie', '#f59e0b', 'Wheat'), ('Boissons', '#3b82f6', 'CupSoda'), ('Produits frais', '#10b981', 'Milk'),
    ('Fruits & légumes', '#22c55e', 'Apple'), ('Boucherie', '#ef4444', 'Beef'), ('Hygiène & beauté', '#ec4899', 'Sparkles'),
    ('Entretien', '#8b5cf6', 'SprayCan'), ('Bébé', '#06b6d4', 'Baby'), ('Boulangerie', '#d97706', 'Croissant'),
]

# (désignation, catégorie, prix achat, prix vente, unité, péremption, au poids, stock)
PRODUITS = [
    ('Riz parfumé 5 kg', 'Épicerie', 3900, 4750, 'U', False, False, 120),
    ('Riz brisé 25 kg', 'Épicerie', 13500, 15500, 'U', False, False, 40),
    ('Huile végétale 1 L', 'Épicerie', 1050, 1300, 'U', False, False, 150),
    ('Huile végétale 5 L', 'Épicerie', 5100, 6200, 'U', False, False, 60),
    ('Sucre en poudre 1 kg', 'Épicerie', 650, 800, 'U', False, False, 200),
    ('Pâtes spaghetti 500 g', 'Épicerie', 300, 400, 'U', False, False, 300),
    ('Concentré de tomate 400 g', 'Épicerie', 420, 550, 'U', True, False, 180),
    ('Lait concentré sucré 397 g', 'Épicerie', 520, 650, 'U', True, False, 140),
    ('Café soluble 200 g', 'Épicerie', 2400, 2950, 'U', False, False, 45),
    ('Cubes bouillon (boîte 100)', 'Épicerie', 1450, 1800, 'U', False, False, 80),
    ('Attiéké sachet 1 kg', 'Épicerie', 400, 550, 'U', True, False, 90),
    ('Eau minérale 1,5 L', 'Boissons', 230, 350, 'U', False, False, 400),
    ('Pack eau minérale 6 × 1,5 L', 'Boissons', 1350, 1900, 'U', False, False, 80),
    ('Jus d\'orange 1 L', 'Boissons', 900, 1250, 'U', True, False, 70),
    ('Soda cola 33 cl', 'Boissons', 280, 400, 'U', True, False, 360),
    ('Jus de bissap 50 cl', 'Boissons', 350, 500, 'U', True, False, 100),
    ('Bière blonde 65 cl', 'Boissons', 550, 750, 'U', True, False, 240),
    ('Yaourt nature (pack 4)', 'Produits frais', 900, 1200, 'U', True, False, 60),
    ('Fromage fondu (8 portions)', 'Produits frais', 1100, 1450, 'U', True, False, 40),
    ('Beurre doux 250 g', 'Produits frais', 1300, 1700, 'U', True, False, 35),
    ('Œufs (plateau de 30)', 'Produits frais', 2600, 3200, 'U', True, False, 50),
    ('Tomates fraîches', 'Fruits & légumes', 600, 900, 'KG', True, True, 80),
    ('Oignons', 'Fruits & légumes', 450, 700, 'KG', True, True, 120),
    ('Bananes plantain', 'Fruits & légumes', 350, 550, 'KG', True, True, 150),
    ('Ananas', 'Fruits & légumes', 400, 650, 'U', True, False, 60),
    ('Poulet entier congelé', 'Boucherie', 2300, 2900, 'U', True, False, 70),
    ('Viande de bœuf', 'Boucherie', 3200, 4200, 'KG', True, True, 40),
    ('Poisson chinchard', 'Boucherie', 1400, 1900, 'KG', True, True, 60),
    ('Savon de toilette 200 g', 'Hygiène & beauté', 280, 400, 'U', False, False, 220),
    ('Dentifrice 75 ml', 'Hygiène & beauté', 550, 750, 'U', False, False, 130),
    ('Shampooing 400 ml', 'Hygiène & beauté', 1400, 1900, 'U', False, False, 60),
    ('Papier toilette (6 rouleaux)', 'Hygiène & beauté', 1050, 1400, 'U', False, False, 110),
    ('Lessive en poudre 1 kg', 'Entretien', 1050, 1400, 'U', False, False, 120),
    ('Eau de javel 1 L', 'Entretien', 380, 550, 'U', False, False, 140),
    ('Liquide vaisselle 750 ml', 'Entretien', 650, 900, 'U', False, False, 90),
    ('Couches bébé taille 4 (x40)', 'Bébé', 5200, 6500, 'U', False, False, 30),
    ('Lait infantile 400 g', 'Bébé', 3900, 4800, 'U', True, False, 25),
    ('Baguette de pain', 'Boulangerie', 120, 150, 'U', True, False, 200),
    ('Pain de mie', 'Boulangerie', 650, 900, 'U', True, False, 40),
    ('Croissant beurre', 'Boulangerie', 200, 300, 'U', True, False, 80),
]

FOURNISSEURS = [
    ('FRS-001', 'Société Ivoirienne de Distribution (SID)', 'Épicerie', 3),
    ('FRS-002', 'Boissons de Côte d\'Ivoire', 'Boissons', 2),
    ('FRS-003', 'Laiterie d\'Abidjan', 'Produits frais', 1),
    ('FRS-004', 'Coopérative maraîchère de Bingerville', 'Fruits & légumes', 1),
    ('FRS-005', 'Hygiène Plus CI', 'Hygiène & beauté', 5),
]

CLIENTS = [('Kouassi', 'Aya Marie', '0707112233'), ('Koné', 'Ibrahim', '0505223344'), ('Traoré', 'Fatoumata', '0101334455'),
           ('Yao', 'Konan Serge', '0707445566'), ('Bamba', 'Mariam', '0505556677'), ('N\'Guessan', 'Eric', '0101667788'),
           ('Diabaté', 'Awa', '0707778899'), ('Ouattara', 'Moussa', '0505889900'), ('Coulibaly', 'Aminata', '0101990011'),
           ('Kouadio', 'Jean-Marc', '0707001122'), ('Touré', 'Salimata', '0505012345'), ('Aka', 'Prisca', '0101123456')]


class Command(BaseCommand):
    help = 'Initialise Market360 (données de référence, et démonstration avec --demo)'

    def add_arguments(self, parser):
        parser.add_argument('--demo', action='store_true', help='Ajoute un jeu de données de démonstration')
        parser.add_argument('--jours', type=int, default=45, help='Historique de ventes de démonstration (jours)')

    def log(self, msg):
        self.stdout.write(f'  • {msg}')

    def handle(self, *args, **opts):
        with transaction.atomic():
            self.reference()
        if opts['demo']:
            from apps.catalogue.models import Produit
            if Produit.objects.exists():
                self.stdout.write(self.style.WARNING('Des produits existent déjà : jeu de démonstration ignoré.'))
            else:
                with transaction.atomic():
                    self.demo(opts['jours'])
        self.stdout.write(self.style.SUCCESS('\nMarket360 est prêt.'))
        self.stdout.write(f'  Connexion : admin / {DEMO_PASSWORD}   (changez ce mot de passe après la première connexion)')
        if opts['demo']:
            self.stdout.write(f'  Comptes démo (même mot de passe) : directeur, caissier1, caissier2, stock, comptable '
                              f'— code PIN superviseur du directeur : 1234')

    # ────────────────────────────────────────────────────────────────────────
    def reference(self):
        from apps.accounts.models import Role, User
        from apps.accounts.permissions_catalog import DEFAULT_ROLES
        from apps.comptabilite.models import CompteComptable, Exercice, Journal
        from apps.comptabilite.plan import JOURNAUX, PLAN_SYSCOHADA
        from apps.organisation.models import Caisse, Magasin, Parametres, Taxe
        from apps.paiements.models import OperateurMobileMoney
        from apps.tresorerie.models import CompteTresorerie

        self.stdout.write(self.style.MIGRATE_HEADING('Données de référence'))
        couleurs = {'admin': '#0f172a', 'directeur': '#059669', 'commercial': '#f59e0b', 'stock': '#0ea5e9',
                    'achats': '#8b5cf6', 'caissier': '#10b981', 'comptable': '#6366f1', 'magasinier': '#64748b',
                    'auditeur': '#ef4444'}
        for code, (nom, desc, perms) in DEFAULT_ROLES.items():
            Role.objects.update_or_create(code=code, defaults={'nom': nom, 'description': desc, 'permissions': perms,
                                                               'is_system': True, 'couleur': couleurs.get(code, '#059669')})
        self.log(f'{len(DEFAULT_ROLES)} rôles')
        par = Parametres.get()
        if not par.adresse:
            par.adresse = 'Boulevard Latrille, Cocody — Abidjan'
            par.telephone = '+225 27 22 00 00 00'
            par.save()
        tva, _ = Taxe.objects.get_or_create(code='TVA18', defaults={'nom': 'TVA 18 %', 'taux': 18, 'par_defaut': True})
        Taxe.objects.get_or_create(code='EXO', defaults={'nom': 'Exonéré (produits de première nécessité)', 'taux': 0})
        Taxe.objects.get_or_create(code='TVA9', defaults={'nom': 'TVA taux réduit 9 %', 'taux': 9})
        self.log('Taxes TVA 18 %, 9 %, exonéré')
        mag, _ = Magasin.objects.get_or_create(code='CCY', defaults={
            'nom': 'Market360 Cocody', 'adresse': 'Boulevard Latrille', 'commune': 'Cocody', 'ville': 'Abidjan',
            'telephone': '+225 27 22 00 00 01', 'heure_ouverture': time(7, 30), 'heure_fermeture': time(22, 0)})
        for i in range(1, 5):
            Caisse.objects.get_or_create(magasin=mag, code=f'C{i:02d}', defaults={'nom': f'Caisse {i:02d}'})
        self.log(f'Magasin « {mag.nom} » et 4 caisses')
        for numero, intitule in PLAN_SYSCOHADA:
            CompteComptable.objects.get_or_create(numero=numero, defaults={'intitule': intitule,
                                                                           'classe': int(numero[0])})
        for code, intitule, type_ in JOURNAUX:
            Journal.objects.get_or_create(code=code, defaults={'intitule': intitule, 'type': type_})
        an = timezone.localdate().year
        Exercice.objects.get_or_create(libelle=f'Exercice {an}', defaults={
            'date_debut': datetime(an, 1, 1).date(), 'date_fin': datetime(an, 12, 31).date()})
        self.log(f'Plan comptable SYSCOHADA ({len(PLAN_SYSCOHADA)} comptes) et {len(JOURNAUX)} journaux')
        comptes = [
            ('CAISSE-CCY', 'Caisse principale Cocody', 'caisse', '', '571', mag),
            ('BQ-SGCI', 'Banque — compte courant', 'banque', '', '521', None),
            ('MM-OM', 'Orange Money marchand', 'mobile_money', 'orange_money', '5521', None),
            ('MM-MTN', 'MTN MoMo marchand', 'mobile_money', 'mtn_momo', '5522', None),
            ('MM-MOOV', 'Moov Money marchand', 'mobile_money', 'moov_money', '5523', None),
            ('MM-WAVE', 'Wave Business', 'mobile_money', 'wave', '5524', None),
            ('TPE', 'Encaissements carte (TPE)', 'banque', '', '5511', None),
        ]
        ct = {}
        for code, nom, type_, op, cc, m in comptes:
            ct[code], _ = CompteTresorerie.objects.get_or_create(code=code, defaults={
                'nom': nom, 'type': type_, 'operateur': op, 'compte_comptable': cc, 'magasin': m})
        self.log(f'{len(comptes)} comptes de trésorerie')
        ops = [('orange_money', 'Orange Money', '#ff7900', 'MM-OM', 1), ('mtn_momo', 'MTN MoMo', '#ffcc00', 'MM-MTN', 1),
               ('moov_money', 'Moov Money', '#0066b3', 'MM-MOOV', 1), ('wave', 'Wave', '#1dc8f2', 'MM-WAVE', 1)]
        for code, nom, coul, cpt, frais in ops:
            OperateurMobileMoney.objects.get_or_create(code=code, defaults={
                'nom': nom, 'couleur': coul, 'compte_tresorerie': ct[cpt], 'frais_pourcentage': frais,
                'numero_marchand': '07 00 00 00 00'})
        self.log('4 opérateurs Mobile Money (mode sandbox)')
        if not User.objects.filter(username='admin').exists():
            User.objects.create_superuser('admin', 'admin@market360.local', DEMO_PASSWORD, first_name='Administrateur',
                                          last_name='Market360', role=Role.objects.get(code='admin'), magasin=mag)
            self.log(f'Utilisateur admin (mot de passe : {DEMO_PASSWORD})')

    # ────────────────────────────────────────────────────────────────────────
    def demo(self, jours):
        from apps.accounts.models import Role, User
        from apps.achats.models import Fournisseur
        from apps.catalogue.barcodes import generate_internal_ean13
        from apps.catalogue.models import Categorie, CodeBarre, Marque, Produit, Unite
        from apps.clients.models import Client
        from apps.core.models import next_reference
        from apps.organisation.models import Caisse, Magasin, Taxe
        from apps.promotions.models import Promotion
        from apps.rh.models import Employe
        from apps.stocks.models import Lot, MouvementStock, Stock
        from apps.tresorerie.models import Depense
        from apps.ventes.models import LigneVente, Paiement, SessionCaisse, Vente

        self.stdout.write(self.style.MIGRATE_HEADING('Jeu de démonstration'))
        rnd = random.Random(360)
        mag = Magasin.objects.get(code='CCY')
        Magasin.objects.get_or_create(code='YOP', defaults={'nom': 'Market360 Yopougon', 'commune': 'Yopougon',
                                                            'adresse': 'Carrefour Siporex'})
        Magasin.objects.get_or_create(code='ENT', defaults={'nom': 'Entrepôt central Vridi', 'type': 'entrepot',
                                                            'commune': 'Port-Bouët', 'adresse': 'Zone industrielle de Vridi'})
        roles = {r.code: r for r in Role.objects.all()}
        users = {}
        for login, prenom, nom, role, poste in [
            ('directeur', 'Awa', 'Konaté', 'directeur', 'Directrice du magasin'),
            ('caissier1', 'Mariam', 'Coulibaly', 'caissier', 'Caissière'),
            ('caissier2', 'Yves', 'Kouamé', 'caissier', 'Caissier'),
            ('stock', 'Ibrahim', 'Sangaré', 'stock', 'Gestionnaire de stock'),
            ('comptable', 'Christelle', 'Assi', 'comptable', 'Comptable'),
        ]:
            u, created = User.objects.get_or_create(username=login, defaults={
                'first_name': prenom, 'last_name': nom, 'email': f'{login}@market360.local', 'role': roles[role],
                'magasin': mag, 'poste': poste})
            if created:
                u.set_password(DEMO_PASSWORD)
                if role == 'directeur':
                    u.set_pin('1234')
                u.save()
            users[login] = u
            Employe.objects.get_or_create(user=u, defaults={
                'matricule': next_reference('EMP', width=4), 'nom': nom, 'prenoms': prenom, 'poste': poste,
                'magasin': mag, 'date_embauche': timezone.localdate() - timedelta(days=rnd.randint(90, 1500)),
                'salaire_base': rnd.choice([150000, 180000, 250000, 400000, 650000])})
        self.log('5 utilisateurs et fiches employés')

        tva = Taxe.objects.get(code='TVA18')
        exo = Taxe.objects.get(code='EXO')
        u_unite, _ = Unite.objects.get_or_create(code='U', defaults={'nom': 'Unité'})
        u_kg, _ = Unite.objects.get_or_create(code='KG', defaults={'nom': 'Kilogramme', 'decimale': True})
        Unite.objects.get_or_create(code='L', defaults={'nom': 'Litre', 'decimale': True})
        marque, _ = Marque.objects.get_or_create(nom='Market360 Sélection')
        cats = {}
        for i, (nom, coul, icone) in enumerate(CATEGORIES):
            cats[nom], _ = Categorie.objects.get_or_create(nom=nom, defaults={'couleur': coul, 'icone': icone, 'ordre': i})
        fours = {}
        for code, nom, cat, delai in FOURNISSEURS:
            fours[cat], _ = Fournisseur.objects.get_or_create(code=code, defaults={
                'raison_sociale': nom, 'ville': 'Abidjan', 'telephone': f'+225 27 21 {rnd.randint(10, 99)} '
                f'{rnd.randint(10, 99)} {rnd.randint(10, 99)}', 'delai_livraison_jours': delai})
        exoneres = {'Riz parfumé 5 kg', 'Riz brisé 25 kg', 'Sucre en poudre 1 kg', 'Baguette de pain', 'Lait infantile 400 g'}
        produits = []
        today = timezone.localdate()
        for i, (des, cat, pa, pv, un, perem, poids, stock) in enumerate(PRODUITS, start=1):
            p = Produit.objects.create(
                code=f'PRD-{i:05d}', designation=des, categorie=cats[cat], marque=marque if i % 4 == 0 else None,
                unite=u_kg if un == 'KG' else u_unite, prix_achat=pa, prix_vente=pv, taxe=exo if des in exoneres else tva,
                stock_min=max(int(stock * 0.15), 3), stock_max=stock * 2, fournisseur_principal=fours.get(cat),
                emplacement=f'R{(i % 12) + 1:02d}-E{(i % 4) + 1}', gere_peremption=perem, vendu_au_poids=poids)
            CodeBarre.objects.create(produit=p, code=generate_internal_ean13(), principal=True,
                                     type='EAN13')
            if des.startswith('Eau minérale 1,5'):
                CodeBarre.objects.create(produit=p, code=generate_internal_ean13(), type='EAN13', quantite=6,
                                         libelle='Pack de 6')
            produits.append((p, stock))
        self.log(f'{len(produits)} produits, {len(cats)} catégories, {len(fours)} fournisseurs')
        from io import StringIO
        from django.core.management import call_command
        call_command('images_produits', stdout=StringIO())
        self.log('Visuels produits générés')

        clients = []
        for nom, prenoms, tel in CLIENTS:
            clients.append(Client.objects.create(nom=nom, prenoms=prenoms, telephone=tel, magasin_inscription=mag))
        self.log(f'{len(clients)} clients fidélité')

        Promotion.objects.create(code='PROMO-HUILE', nom='Huile -10 %', type='pourcentage', valeur=10,
                                 portee='produits', date_debut=today - timedelta(days=5),
                                 date_fin=today + timedelta(days=20)).produits.add(
            *[p for p, _ in produits if p.designation.startswith('Huile')])
        Promotion.objects.create(code='SODA-3+1', nom='3 sodas achetés, 1 offert', type='x_achetes_y_offerts',
                                 quantite_achetee=3, quantite_offerte=1, portee='produits',
                                 date_debut=today - timedelta(days=2), date_fin=today + timedelta(days=12)).produits.add(
            *[p for p, _ in produits if 'Soda' in p.designation])
        promo_cat = Promotion.objects.create(code='FRAIS-WE', nom='Week-end frais -15 %', type='pourcentage', valeur=15,
                                             portee='categories', date_debut=today - timedelta(days=30),
                                             date_fin=today + timedelta(days=60), jours=[5, 6])
        promo_cat.categories.add(cats['Produits frais'])
        Promotion.objects.create(code='FIDELE-OR', nom='Clients Or : -5 % sur tout', type='pourcentage', valeur=5,
                                 portee='tous', cible='niveau', niveau_min='or', date_debut=today - timedelta(days=60),
                                 date_fin=today + timedelta(days=300), priorite=1)
        self.log('4 promotions')

        # ── Historique de ventes ──
        caisses = list(Caisse.objects.filter(magasin=mag).order_by('code')[:2])
        caissiers = [users['caissier1'], users['caissier2']]
        modes = ['especes'] * 55 + ['orange_money'] * 16 + ['mtn_momo'] * 10 + ['wave'] * 12 + ['moov_money'] * 3 + \
                ['carte'] * 4
        vendus = {p.id: Decimal(0) for p, _ in produits}
        poids_prod = [max(1, int(10000 / float(p.prix_vente))) for p, _ in produits]
        nb_ventes = 0
        tz = timezone.get_current_timezone()
        for j in range(jours, 0, -1):
            d = today - timedelta(days=j - 1)
            facteur = 1.35 if d.weekday() in (5, 6) else 1.0
            for k, (caisse, caissier) in enumerate(zip(caisses, caissiers)):
                ouverture = timezone.make_aware(datetime.combine(d, time(7, 30)), tz)
                en_cours = (d == today)
                s = SessionCaisse.objects.create(
                    reference=f'SC{caisse.code}{d:%y%m%d}', caisse=caisse, magasin=mag, caissier=caissier,
                    statut='ouverte' if en_cours else 'cloturee', fond_initial=25000)
                SessionCaisse.objects.filter(pk=s.pk).update(ouverture_at=ouverture)
                n = int(rnd.randint(14, 24) * facteur)
                if en_cours:
                    n = max(3, int(n * min(max((timezone.localtime().hour - 7) / 14, 0.1), 1)))
                total_especes = Decimal(0)
                for _ in range(n):
                    h = rnd.choices(range(8, 22), weights=[3, 4, 5, 6, 8, 6, 4, 4, 5, 7, 9, 8, 5, 3])[0]
                    dt = timezone.make_aware(datetime.combine(d, time(h, rnd.randint(0, 59), rnd.randint(0, 59))), tz)
                    if dt > timezone.now():
                        dt = timezone.now() - timedelta(minutes=rnd.randint(1, 60))
                    lignes = []
                    for p, _ in rnd.choices(produits, weights=poids_prod, k=rnd.randint(1, 7)):
                        if any(l[0].id == p.id for l in lignes):
                            continue
                        q = Decimal(str(round(rnd.uniform(0.5, 2.5), 2))) if p.vendu_au_poids else Decimal(rnd.choice([1, 1, 1, 2, 2, 3]))
                        lignes.append((p, q))
                    ttc_tot = ht_tot = cout = Decimal(0)
                    objs = []
                    for p, q in lignes:
                        ttc = (p.prix_vente * q).quantize(Decimal('1'))
                        taux = p.taxe.taux if p.taxe else Decimal(0)
                        ht = (ttc / (1 + taux / 100)).quantize(Decimal('1'))
                        objs.append(LigneVente(produit=p, designation=p.designation, quantite=q, prix_unitaire=p.prix_vente,
                                               taux_tva=taux, montant_ht=ht, montant_tva=ttc - ht, montant_ttc=ttc,
                                               cout_unitaire=p.prix_achat, code_barre=''))
                        ttc_tot += ttc
                        ht_tot += ht
                        cout += p.prix_achat * q
                        vendus[p.id] += q
                    client = rnd.choice(clients) if rnd.random() < 0.35 else None
                    mode = rnd.choice(modes)
                    recu = ttc_tot if mode != 'especes' else ((ttc_tot / 500).to_integral_value(rounding='ROUND_UP') * 500)
                    v = Vente.objects.create(
                        numero=f'TK{mag.code}{d:%y%m%d}-{caisse.code}-{nb_ventes:05d}', session=s, caisse=caisse,
                        magasin=mag, caissier=caissier, client=client, statut='validee', total_brut=ttc_tot,
                        total_ht=ht_tot, total_tva=ttc_tot - ht_tot, total_ttc=ttc_tot, montant_recu=recu,
                        monnaie_rendue=recu - ttc_tot, cout_total=cout, created_at=dt, validated_at=dt,
                        points_gagnes=int(ttc_tot // 1000) if client else 0)
                    for o in objs:
                        o.vente = v
                    LigneVente.objects.bulk_create(objs)
                    Paiement.objects.create(vente=v, mode=mode, montant=ttc_tot, montant_recu=recu,
                                            monnaie_rendue=recu - ttc_tot, statut='confirme')
                    if mode == 'especes':
                        total_especes += ttc_tot
                    if client:
                        client.total_achats += ttc_tot
                        client.nb_visites += 1
                        client.points += v.points_gagnes
                        client.derniere_visite = dt
                    nb_ventes += 1
                if not en_cours:
                    ecart = Decimal(rnd.choice([0, 0, 0, 0, 0, -500, 500, -1000, -2500]))
                    fin = timezone.make_aware(datetime.combine(d, time(22, 5)), tz)
                    SessionCaisse.objects.filter(pk=s.pk).update(
                        fermeture_at=fin, cloturee_at=fin, especes_theoriques=25000 + total_especes,
                        especes_comptees=25000 + total_especes + ecart, ecart_especes=ecart,
                        cloture_validee_par=users['directeur'])
        for c in clients:
            c.recalculer_niveau()
            c.save()
        self.log(f'{nb_ventes} ventes sur {jours} jours (sessions clôturées)')

        # ── Stocks (après ventes) ──
        for idx, (p, stock) in enumerate(produits):
            restant = Decimal(stock) - vendus[p.id] * Decimal('0.35')
            # Plancher réaliste : le rayon reste approvisionné (pas de rupture artificielle en boutique)
            plancher = Decimal(str(p.stock_min)) * Decimal(str(round(rnd.uniform(1.5, 3), 2)))
            restant = max(restant, plancher)
            if idx in (2, 21, 33):
                restant = Decimal(str(p.stock_min)) - 1  # quelques stocks faibles pour les alertes
            restant = max(restant, Decimal(0)).quantize(Decimal('0.001'))
            if not p.vendu_au_poids:
                restant = restant.to_integral_value()
            Stock.objects.create(produit=p, magasin=mag, quantite=restant)
            MouvementStock.objects.create(produit=p, magasin=mag, type='stock_initial', quantite=restant,
                                          quantite_avant=0, quantite_apres=restant, cout_unitaire=p.prix_achat,
                                          reference='INIT', motif='Stock initial (démonstration)')
            if p.gere_peremption and restant > 0:
                jours_p = rnd.choice([-3, 4, 12, 25, 60, 120, 200])
                Lot.objects.create(produit=p, magasin=mag, numero_lot=f'L{rnd.randint(1000, 9999)}',
                                   date_peremption=today + timedelta(days=jours_p), quantite_initiale=restant,
                                   quantite_restante=restant)
        self.log('Stocks, lots et dates de péremption')
        for cat, lib, montant in [('electricite', 'Facture CIE', 485000), ('loyer', 'Loyer du mois', 1200000),
                                  ('transport', 'Carburant livraisons', 65000), ('telecom', 'Abonnement internet', 45000)]:
            Depense.objects.create(reference=next_reference('DEP', daily=True), magasin=mag, categorie=cat, libelle=lib,
                                   montant=montant, date=today - timedelta(days=rnd.randint(1, 20)),
                                   beneficiaire='Prestataire', statut='brouillon')
        self.log('Dépenses à valider')
        from apps.tresorerie.models import CompteTresorerie
        for code, solde in [('BQ-SGCI', 18500000), ('CAISSE-CCY', 420000), ('MM-OM', 1265000), ('MM-MTN', 734000),
                            ('MM-MOOV', 158000), ('MM-WAVE', 912000), ('TPE', 0)]:
            CompteTresorerie.objects.filter(code=code).update(solde_initial=solde)
        self.log('Soldes d\'ouverture de trésorerie')
