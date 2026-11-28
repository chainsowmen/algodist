"""
Tout ce qui concerne les images (avec Pillow).

Pourquoi stocker les pixels bruts et pas le fichier PNG/JPEG ?
Un fichier compressé est très fragile : un seul octet perdu au milieu
d'un flux PNG ou JPEG rend souvent toute la suite illisible. Les pixels
bruts (Image.tobytes()), eux, n'ont aucune structure cachée : un octet
perdu = un pixel faux, rien de plus. Avec le découpage par lignes
entrelacées (decoupage.py), une panne devient quelques lignes noires
réparties sur l'image, que l'on peut combler en regardant les voisines.
"""

import io
import math

from PIL import Image, UnidentifiedImageError

# Modes où chaque canal tient sur un octet : la moyenne octet par octet
# de deux lignes a alors un sens. Les autres modes sont convertis.
MODES_ACCEPTES = ("L", "LA", "RGB", "RGBA")


def ouvrir_image(contenu):
    """Renvoie l'image Pillow, ou None si le contenu n'est pas une image lisible."""
    try:
        image = Image.open(io.BytesIO(contenu))
        image.load()              # décode vraiment (open() ne lit que l'en-tête)
        return image
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None


def mode_utilisable(image):
    """
    Mode dans lequel on stocke les pixels. Une image à palette ("P") est
    convertie : sinon tobytes() donnerait des numéros de couleur dont la
    moyenne ne veut rien dire, et la palette serait perdue.
    """
    if image.mode in MODES_ACCEPTES:
        return image.mode
    transparente = "A" in image.getbands() or "transparency" in image.info
    return "RGBA" if transparente else "RGB"


def analyser_image(contenu):
    """
    Renvoie (infos, pixels) pour une image, ou (None, None) sinon.
    infos : format, largeur, hauteur, mode, octets_par_ligne, type_mime.
    Pour un GIF animé, seule la première image est gardée.
    """
    image = ouvrir_image(contenu)
    if image is None:
        return None, None
    format_origine = image.format
    mode = mode_utilisable(image)
    if image.mode != mode:
        image = image.convert(mode)
    pixels = image.tobytes()
    largeur, hauteur = image.size
    infos = {"format": format_origine, "largeur": largeur, "hauteur": hauteur, "mode": mode,
             "octets_par_ligne": len(pixels) // hauteur,
             "type_mime": Image.MIME.get(format_origine, "application/octet-stream")}
    return infos, pixels


def pixels_vers_image(pixels, infos):
    """Recrée l'image à partir des pixels bruts et des métadonnées."""
    return Image.frombytes(infos["mode"], (infos["largeur"], infos["hauteur"]), pixels)


def vers_png(image):
    """
    On rend toujours du PNG : il est sans perte. Réenregistrer en JPEG
    ajouterait une nouvelle compression avec perte aux pixels restaurés.
    """
    sortie = io.BytesIO()
    image.save(sortie, format="PNG")
    return sortie.getvalue()


def vignette_png(contenu, cote_max=512):
    """Petite copie de référence de l'image d'origine (affichage seulement)."""
    image = ouvrir_image(contenu)
    image = image.convert(mode_utilisable(image))
    image.thumbnail((cote_max, cote_max))
    return vers_png(image)


# ----------------------------------------------------------------------
# Combler les lignes perdues
# ----------------------------------------------------------------------
def voisines_connues(perdues, hauteur):
    """
    Pour chaque ligne perdue n : (ligne connue la plus proche au-dessus,
    ligne connue la plus proche en dessous), None s'il n'y en a pas.
    Deux balayages (de haut en bas puis de bas en haut) suffisent.
    """
    perdues = set(perdues)
    dessus, dessous = {}, {}
    derniere = None
    for n in range(hauteur):
        if n in perdues:
            dessus[n] = derniere
        else:
            derniere = n
    derniere = None
    for n in reversed(range(hauteur)):
        if n in perdues:
            dessous[n] = derniere
        else:
            derniere = n
    return {n: (dessus[n], dessous[n]) for n in perdues}


def interpoler_lignes(pixels, octets_par_ligne, perdues):
    """
    Remplace chaque ligne perdue par la moyenne de ses voisines connues
    (interpolation simple). S'il n'y a de voisine que d'un côté (bord de
    l'image), on la recopie. S'il n'y en a aucune, la ligne reste noire.
    """
    hauteur = len(pixels) // octets_par_ligne
    resultat = bytearray(pixels)

    def ligne(n):
        return pixels[n * octets_par_ligne:(n + 1) * octets_par_ligne]

    for n, (haut, bas) in voisines_connues(perdues, hauteur).items():
        if haut is not None and bas is not None:
            nouvelle = bytes((a + b) // 2 for a, b in zip(ligne(haut), ligne(bas)))
        elif haut is not None or bas is not None:
            nouvelle = ligne(haut if haut is not None else bas)
        else:
            continue
        resultat[n * octets_par_ligne:(n + 1) * octets_par_ligne] = nouvelle
    return bytes(resultat)


def psnr(original, reconstruit):
    """
    Rapport signal sur bruit de crête, en dB : 10 log10(255² / EQM).
    Plus il est haut, plus l'image ressemble à l'original ; au-delà de
    ~30 dB la différence est difficile à voir. Infini si identiques.
    """
    if len(original) != len(reconstruit):
        raise ValueError("Les deux images doivent avoir la même taille")
    somme = sum((a - b) * (a - b) for a, b in zip(original, reconstruit))
    if somme == 0:
        return math.inf
    erreur_quadratique_moyenne = somme / len(original)
    return 10 * math.log10(255 * 255 / erreur_quadratique_moyenne)
