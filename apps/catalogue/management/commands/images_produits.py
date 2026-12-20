"""
Génère des visuels produits (PNG 600×600) pour les articles sans photo :
dégradé aux couleurs de la catégorie, pastille blanche, illustration (emoji couleur) et badge de format.

    python manage.py images_produits            # produits sans photo uniquement
    python manage.py images_produits --force    # régénère tout
"""
import io
import os
import re
import unicodedata

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from apps.catalogue.models import Produit

SIZE = 600

# Mot-clé (sans accents, minuscules) → illustration. Le premier mot-clé trouvé l'emporte.
ICONES = [
    ('couche', '🧷'), ('infantile', '🍼'), ('biere', '🍺'), ('pack eau', '💧'), ('eau minerale', '💧'),
    ('jus d\'orange', '🍊'), ('orange', '🍊'), ('bissap', '🌺'), ('soda', '🥤'), ('cola', '🥤'),
    ('poisson', '🐟'), ('poulet', '🍗'), ('boeuf', '🥩'), ('viande', '🥩'),
    ('baguette', '🥖'), ('croissant', '🥐'), ('pain', '🍞'),
    ('javel', '🧴'), ('lessive', '🧺'), ('vaisselle', '🧽'),
    ('attieke', '🥣'), ('cafe', '☕'), ('concentre de tomate', '🥫'), ('bouillon', '🧂'), ('huile', '🫒'),
    ('lait concentre', '🥛'), ('pate', '🍝'), ('spaghetti', '🍝'), ('riz', '🍚'), ('sucre', '🍬'),
    ('ananas', '🍍'), ('banane', '🍌'), ('plantain', '🍌'), ('oignon', '🧅'), ('tomate', '🍅'),
    ('dentifrice', '🪥'), ('papier toilette', '🧻'), ('savon', '🧼'), ('shampo', '🧴'),
    ('beurre', '🧈'), ('fromage', '🧀'), ('oeuf', '🥚'), ('yaourt', '🥛'), ('lait', '🥛'),
]
PAR_CATEGORIE = {'epicerie': '🛒', 'boissons': '🥤', 'boucherie': '🥩', 'boulangerie': '🍞', 'entretien': '🧽',
                 'fruits': '🥗', 'hygiene': '🧴', 'frais': '🧀', 'bebe': '🍼'}
FORMAT = re.compile(r'(\d+(?:[.,]\d+)?\s?(?:kg|g|l|cl|ml)\b|\(x?\d+\)|\d+\s?×\s?\d+(?:[.,]\d+)?\s?l|\(.*?\))', re.I)


def norm(s):
    s = (s or '').replace('œ', 'oe').replace('Œ', 'Oe')
    return unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode().lower()


def hex_rgb(h, defaut=(16, 185, 129)):
    h = (h or '').lstrip('#')
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) if len(h) == 6 else defaut


def melange(c, blanc, t):
    return tuple(int(c[i] + (blanc[i] - c[i]) * t) for i in range(3))


def police(noms, taille):
    dossiers = ['C:/Windows/Fonts', '/usr/share/fonts/truetype/dejavu', '/usr/share/fonts/truetype/noto',
                '/System/Library/Fonts', '/usr/share/fonts']
    for nom in noms:
        for d in dossiers:
            p = os.path.join(d, nom)
            if os.path.exists(p):
                try:
                    return ImageFont.truetype(p, taille)
                except OSError:
                    pass
    return None


def generer(produit):
    base = hex_rgb(getattr(produit.categorie, 'couleur', None))
    clair, tres_clair = melange(base, (255, 255, 255), 0.72), melange(base, (255, 255, 255), 0.9)
    # Fond : dégradé diagonal doux
    fond = Image.new('RGB', (SIZE, SIZE), tres_clair)
    px = fond.load()
    for y in range(SIZE):
        for x in range(0, SIZE, 2):
            t = (x + y) / (2 * SIZE)
            c = melange(tres_clair, clair, t)
            px[x, y] = c
            if x + 1 < SIZE:
                px[x + 1, y] = c
    img = fond.convert('RGBA')
    d = ImageDraw.Draw(img)
    # Halos décoratifs
    deco = Image.new('RGBA', (SIZE, SIZE), (0, 0, 0, 0))
    dd = ImageDraw.Draw(deco)
    dd.ellipse((-120, -140, 260, 240), fill=(*base, 28))
    dd.ellipse((380, 400, 720, 740), fill=(*base, 22))
    img = Image.alpha_composite(img, deco)
    # Ombre + pastille blanche
    ombre = Image.new('RGBA', (SIZE, SIZE), (0, 0, 0, 0))
    ImageDraw.Draw(ombre).ellipse((128, 140, 472, 484), fill=(*melange(base, (0, 0, 0), 0.4), 70))
    img = Image.alpha_composite(img, ombre.filter(ImageFilter.GaussianBlur(22)))
    d = ImageDraw.Draw(img)
    d.ellipse((120, 112, 480, 472), fill=(255, 255, 255, 255))

    nom = norm(produit.designation)
    icone = next((e for k, e in ICONES if k in nom), None)
    if not icone:
        cat = norm(getattr(produit.categorie, 'nom', ''))
        icone = next((e for k, e in PAR_CATEGORIE.items() if k in cat), None)
    f_emoji = police(['seguiemj.ttf', 'NotoColorEmoji.ttf', 'Apple Color Emoji.ttc'], 109)
    rendu = False
    if icone and f_emoji:
        try:
            calque = Image.new('RGBA', (300, 300), (0, 0, 0, 0))
            ImageDraw.Draw(calque).text((150, 150), icone, font=f_emoji, embedded_color=True, anchor='mm')
            bbox = calque.getbbox()
            if bbox:
                calque = calque.crop(bbox)
                k = 230 / max(calque.size)
                calque = calque.resize((int(calque.width * k), int(calque.height * k)), Image.LANCZOS)
                img.alpha_composite(calque, (300 - calque.width // 2, 292 - calque.height // 2))
                rendu = True
        except Exception:  # noqa: BLE001 — police sans couleur : on passe aux initiales
            rendu = False
    if not rendu:
        f = police(['segoeuib.ttf', 'arialbd.ttf', 'DejaVuSans-Bold.ttf'], 150) or ImageFont.load_default()
        initiales = ''.join(w[0] for w in re.findall(r'[A-Za-zÀ-ÿ]+', produit.designation)[:2]).upper()
        d.text((300, 292), initiales or '?', font=f, fill=(*base, 255), anchor='mm')

    # Badge de format (5 kg, 1 L, x40…)
    m = FORMAT.search(produit.designation)
    if m:
        txt = re.sub(r'^x\s?', '× ', m.group(1).strip('()'))
        f = police(['segoeuib.ttf', 'arialbd.ttf', 'DejaVuSans-Bold.ttf'], 34) or ImageFont.load_default()
        w = d.textlength(txt, font=f) + 44
        x0, y0 = 300 - w / 2, 500
        d.rounded_rectangle((x0, y0, x0 + w, y0 + 58), radius=29, fill=(*melange(base, (0, 0, 0), 0.15), 255))
        d.text((300, y0 + 29), txt, font=f, fill=(255, 255, 255, 255), anchor='mm')

    buf = io.BytesIO()
    img.convert('RGB').save(buf, 'PNG', optimize=True)
    return buf.getvalue()


class Command(BaseCommand):
    help = 'Génère les visuels des produits sans photo.'

    def add_arguments(self, parser):
        parser.add_argument('--force', action='store_true', help='Régénère aussi les produits ayant déjà une photo')

    def handle(self, *args, **opts):
        qs = Produit.objects.select_related('categorie')
        if not opts['force']:
            qs = qs.filter(photo__in=['', None])
        n = 0
        for p in qs:
            if p.photo and opts['force']:
                p.photo.delete(save=False)
            p.photo.save(f'{p.code or p.id}.png', ContentFile(generer(p)), save=False)
            Produit.objects.filter(pk=p.pk).update(photo=p.photo.name)  # sans toucher l'historique des prix
            n += 1
        self.stdout.write(self.style.SUCCESS(f'{n} visuel(s) produit généré(s).'))
