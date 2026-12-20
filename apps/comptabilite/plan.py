"""Extrait du plan comptable SYSCOHADA révisé adapté à la distribution."""

PLAN_SYSCOHADA = [
    ('101', 'Capital social'), ('121', 'Report à nouveau créditeur'), ('131', 'Résultat net : bénéfice'),
    ('139', 'Résultat net : perte'), ('162', 'Emprunts auprès des établissements de crédit'),
    ('2441', 'Matériel de bureau'), ('2444', 'Matériel informatique'), ('245', 'Matériel de transport'),
    ('311', 'Marchandises'),
    ('401', 'Fournisseurs, dettes en compte'), ('4091', 'Fournisseurs, avances versées'),
    ('411', 'Clients'), ('4191', 'Clients, avances reçues (commandes en ligne)'),
    ('421', 'Personnel, avances et acomptes'), ('422', 'Personnel, rémunérations dues'),
    ('4431', 'État, TVA facturée sur ventes'), ('4452', 'État, TVA récupérable sur achats'),
    ('4441', 'État, TVA due'), ('447', 'État, impôts retenus à la source'),
    ('471', "Débiteurs et créditeurs divers — compte d'attente"),
    ('521', 'Banques locales'), ('5511', 'Monnaie électronique — carte bancaire'),
    ('5521', 'Monnaie électronique — Orange Money'), ('5522', 'Monnaie électronique — MTN MoMo'),
    ('5523', 'Monnaie électronique — Moov Money'), ('5524', 'Monnaie électronique — Wave'),
    ('571', 'Caisse siège / magasins'), ('585', 'Virements de fonds'),
    ('601', 'Achats de marchandises'), ('6031', 'Variation des stocks de marchandises'),
    ('6051', 'Fournitures non stockables — eau'), ('6052', 'Fournitures non stockables — électricité'),
    ('6055', 'Fournitures de bureau'), ('6181', 'Transports sur achats / livraisons'),
    ('622', 'Locations et charges locatives'), ('624', 'Entretien, réparations et maintenance'),
    ('627', 'Publicité, publications, relations publiques'), ('628', 'Frais de télécommunications'),
    ('631', 'Frais bancaires et de transaction'), ('6371', 'Rémunérations de personnel extérieur (sécurité)'),
    ('641', 'Impôts et taxes directs'), ('658', 'Charges diverses'),
    ('6588', 'Charges diverses — écarts de caisse et pertes'), ('661', 'Rémunérations directes versées au personnel'),
    ('701', 'Ventes de marchandises'), ('7019', 'Rabais, remises et ristournes accordés'),
    ('758', 'Produits divers — écarts de caisse'),
]

JOURNAUX = [
    ('VT', 'Journal des ventes', 'ventes'), ('AC', 'Journal des achats', 'achats'),
    ('CA', 'Journal de caisse', 'caisse'), ('BQ', 'Journal de banque', 'banque'),
    ('MM', 'Journal Mobile Money', 'mobile_money'), ('OD', 'Opérations diverses', 'od'),
]

# Compte de trésorerie par moyen de paiement
COMPTE_MODE = {
    'especes': '571', 'orange_money': '5521', 'mtn_momo': '5522', 'moov_money': '5523', 'wave': '5524',
    'carte': '5511',
}
COMPTE_TYPE_TRESORERIE = {'caisse': '571', 'banque': '521', 'mobile_money': '5521'}

COMPTE_DEPENSE = {
    'loyer': '622', 'electricite': '6052', 'salaires': '661', 'transport': '6181', 'entretien': '624',
    'fournitures': '6055', 'marketing': '627', 'impots': '641', 'telecom': '628', 'securite': '6371', 'autre': '658',
}
