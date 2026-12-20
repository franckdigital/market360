"""
Catalogue des permissions fonctionnelles et rôles par défaut.
Chaque rôle dispose d'une liste de codes (« module.action »), « * » = tous droits.
"""

CATALOG = [
    ('Pilotage', [
        ('dashboard.voir', 'Voir le tableau de bord'),
        ('bi.voir', 'Consulter le reporting & BI'),
        ('assistant.utiliser', "Utiliser l'assistant intelligent"),
        ('multi_magasin', 'Accéder aux données de tous les magasins'),
    ]),
    ('Administration', [
        ('admin.etablissements', 'Gérer établissements, caisses et taxes'),
        ('admin.utilisateurs', 'Gérer les utilisateurs'),
        ('admin.roles', 'Gérer les rôles et autorisations'),
        ('admin.parametres', 'Modifier les paramètres généraux'),
    ]),
    ('Produits', [
        ('produits.voir', 'Consulter les produits'),
        ('produits.gerer', 'Créer / modifier les produits'),
        ('produits.supprimer', 'Supprimer des produits'),
        ('produits.modifier_prix', 'Modifier les prix'),
        ('produits.importer', 'Importer des produits (Excel)'),
    ]),
    ('Achats', [
        ('achats.voir', 'Consulter achats et fournisseurs'),
        ('achats.gerer', 'Créer commandes et fournisseurs'),
        ('achats.valider', 'Valider les commandes (hiérarchie)'),
        ('achats.annuler', 'Annuler une commande'),
        ('receptions.effectuer', 'Réceptionner des marchandises'),
        ('receptions.valider', 'Valider une réception'),
    ]),
    ('Stocks', [
        ('stocks.voir', 'Consulter les stocks'),
        ('stocks.ajuster', 'Ajuster le stock'),
        ('stocks.transferer', 'Transférer entre magasins'),
        ('inventaires.effectuer', 'Réaliser un inventaire'),
        ('inventaires.valider', 'Valider un inventaire'),
    ]),
    ('Caisse & ventes', [
        ('ventes.vendre', 'Vendre en caisse'),
        ('ventes.voir', 'Consulter ses ventes'),
        ('ventes.voir_toutes', 'Consulter toutes les ventes'),
        ('ventes.remise', 'Appliquer une remise (plafonnée)'),
        ('ventes.autoriser', 'Autoriser remises / annulations (responsable)'),
        ('ventes.annuler', 'Annuler une vente validée'),
        ('ventes.rembourser', 'Effectuer retours et remboursements'),
        ('caisse.ouvrir', 'Ouvrir / fermer sa session de caisse'),
        ('caisse.valider_cloture', 'Valider les clôtures de caisse'),
    ]),
    ('Mobile Money', [
        ('paiements.voir', 'Consulter les transactions'),
        ('paiements.validation_manuelle', 'Valider manuellement un paiement'),
        ('paiements.rapprochement', 'Effectuer les rapprochements'),
        ('paiements.configurer', 'Configurer les opérateurs'),
    ]),
    ('Clients & promotions', [
        ('clients.voir', 'Consulter les clients'),
        ('clients.gerer', 'Gérer clients et fidélité'),
        ('promotions.voir', 'Consulter les promotions'),
        ('promotions.gerer', 'Gérer prix et promotions'),
    ]),
    ('Finance', [
        ('tresorerie.voir', 'Consulter la trésorerie'),
        ('tresorerie.gerer', 'Saisir les opérations de trésorerie'),
        ('depenses.valider', 'Valider les dépenses'),
        ('comptabilite.voir', 'Consulter la comptabilité'),
        ('comptabilite.gerer', 'Saisir / valider les écritures'),
    ]),
    ('Ressources & logistique', [
        ('rh.voir', 'Consulter les ressources humaines'),
        ('rh.gerer', 'Gérer le personnel'),
        ('logistique.voir', 'Consulter la logistique'),
        ('logistique.gerer', 'Gérer la logistique'),
        ('pertes.valider', 'Valider les pertes'),
        ('ecommerce.voir', 'Consulter les commandes en ligne'),
        ('ecommerce.gerer', 'Traiter les commandes en ligne'),
    ]),
    ('Sécurité', [
        ('audit.voir', "Consulter le journal d'audit"),
        ('securite.gerer', 'Gérer la sécurité et les sauvegardes'),
    ]),
]

ALL_CODES = [code for _, perms in CATALOG for code, _ in perms]

DEFAULT_ROLES = {
    'admin': ('Administrateur général', 'Configuration et supervision globale', ['*']),
    'directeur': ('Directeur du supermarché', 'Pilotage des activités', [
        'dashboard.voir', 'bi.voir', 'assistant.utiliser', 'multi_magasin',
        'produits.voir', 'produits.gerer', 'produits.modifier_prix',
        'achats.voir', 'achats.valider', 'achats.annuler', 'receptions.valider',
        'stocks.voir', 'stocks.ajuster', 'stocks.transferer', 'inventaires.valider',
        'ventes.voir', 'ventes.voir_toutes', 'ventes.autoriser', 'ventes.annuler', 'ventes.rembourser',
        'caisse.valider_cloture', 'paiements.voir', 'paiements.validation_manuelle', 'paiements.rapprochement',
        'clients.voir', 'clients.gerer', 'promotions.voir', 'promotions.gerer',
        'tresorerie.voir', 'depenses.valider', 'comptabilite.voir', 'rh.voir', 'rh.gerer',
        'logistique.voir', 'pertes.valider', 'ecommerce.voir', 'ecommerce.gerer', 'audit.voir',
    ]),
    'commercial': ('Responsable commercial', 'Suivi des ventes', [
        'dashboard.voir', 'bi.voir', 'assistant.utiliser', 'produits.voir', 'stocks.voir',
        'ventes.voir', 'ventes.voir_toutes', 'ventes.autoriser', 'clients.voir', 'clients.gerer',
        'promotions.voir', 'promotions.gerer', 'produits.modifier_prix', 'ecommerce.voir', 'ecommerce.gerer',
    ]),
    'stock': ('Gestionnaire de stock', 'Entrées, sorties et inventaires', [
        'dashboard.voir', 'produits.voir', 'produits.gerer', 'produits.importer', 'stocks.voir', 'stocks.ajuster',
        'stocks.transferer', 'inventaires.effectuer', 'inventaires.valider', 'receptions.effectuer',
        'receptions.valider', 'achats.voir', 'logistique.voir', 'logistique.gerer',
    ]),
    'achats': ('Responsable achats', 'Fournisseurs et commandes', [
        'dashboard.voir', 'produits.voir', 'produits.gerer', 'achats.voir', 'achats.gerer', 'achats.valider',
        'achats.annuler', 'receptions.valider', 'stocks.voir', 'logistique.voir', 'logistique.gerer',
    ]),
    'caissier': ('Caissier', 'Ventes et encaissements', [
        'ventes.vendre', 'ventes.voir', 'ventes.remise', 'caisse.ouvrir', 'produits.voir', 'clients.voir',
    ]),
    'comptable': ('Comptable', 'Comptabilité et rapprochements', [
        'dashboard.voir', 'bi.voir', 'ventes.voir', 'ventes.voir_toutes', 'achats.voir',
        'paiements.voir', 'paiements.rapprochement', 'tresorerie.voir', 'tresorerie.gerer',
        'comptabilite.voir', 'comptabilite.gerer', 'multi_magasin',
    ]),
    'magasinier': ('Magasinier', 'Réception et rangement', [
        'produits.voir', 'stocks.voir', 'receptions.effectuer', 'inventaires.effectuer', 'logistique.voir',
    ]),
    'auditeur': ('Auditeur', 'Contrôle et consultation des opérations', [
        'dashboard.voir', 'bi.voir', 'multi_magasin', 'produits.voir', 'achats.voir', 'stocks.voir',
        'ventes.voir', 'ventes.voir_toutes', 'paiements.voir', 'clients.voir', 'promotions.voir',
        'tresorerie.voir', 'comptabilite.voir', 'rh.voir', 'logistique.voir', 'audit.voir', 'ecommerce.voir',
    ]),
}

# Profils pour lesquels la double authentification est fortement recommandée
SENSITIVE_ROLES = {'admin', 'directeur', 'comptable'}
