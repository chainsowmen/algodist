"""
Reconstitution d'un fichier à partir des morceaux de données retrouvés.

Le central appelle restituer(meta, recuperees) après la lecture, qu'elle
ait été normale ou dégradée. recuperees = {index: octets} contient les
morceaux de données retrouvés ET vérifiés (hash des métadonnées) ; les
autres sont perdus et sont remplacés par des zéros.

Statut renvoyé :
    "intact"  le contenu reconstitué a le hash d'origine ;
    "degrade" il manque des morceaux, mais au moins un octet utile est retrouvé ;
    "perdu"   aucun morceau de données n'a pu être retrouvé.

Pour une image, on rend toujours du PNG (sans perte), en deux versions
si elle est dégradée : "brute" (lignes perdues en noir) et "interpolee"
(lignes perdues remplacées par la moyenne de leurs voisines).

Pas de Flask ici : ce module est testé directement (tests/test_mode_degrade.py).
"""

import hashlib
import os

import decoupage
import images


def restituer(meta, recuperees):
    """
    Renvoie un dictionnaire : statut, pourcentage_recupere, morceaux_perdus
    (index), plages_perdues ou lignes_perdues, et versions {nom: octets}.
    """
    k = meta["parametres"]["k"]
    perdus = [j for j in range(k) if j not in recuperees]
    if meta["decoupage"] == decoupage.LIGNES_ENTRELACEES:
        resultat = restituer_image(meta, recuperees, perdus)
    else:
        resultat = restituer_octets(meta, recuperees, perdus)
    resultat["morceaux_perdus"] = perdus
    return resultat


def statut_et_pourcentage(meta, donnees, octets_perdus):
    """Le hash tranche pour "intact" ; sinon on compte les octets utiles retrouvés."""
    taille = meta["taille_donnees"]
    if hashlib.sha256(donnees).hexdigest() == meta["sha256_donnees"]:
        return "intact", 100.0
    recuperes = taille - octets_perdus
    if recuperes <= 0:
        return "perdu", 0.0
    return "degrade", round(100 * recuperes / taille, 1)


# ----------------------------------------------------------------------
# Fichier ordinaire (texte ou binaire)
# ----------------------------------------------------------------------
def restituer_octets(meta, recuperees, perdus):
    k, taille_morceau = meta["parametres"]["k"], meta["taille_morceau"]
    contenu = decoupage.assembler_contigu(recuperees, k, taille_morceau, meta["taille_donnees"])
    plages = decoupage.plages_perdues_contigu(perdus, taille_morceau, meta["taille_donnees"])
    statut, pourcentage = statut_et_pourcentage(meta, contenu, sum(fin - debut for debut, fin in plages))
    if statut == "intact":
        plages = []        # seuls des morceaux de padding manquaient
    versions = {} if statut == "perdu" else {"fichier": contenu}
    return {"statut": statut, "pourcentage_recupere": pourcentage,
            "plages_perdues": plages, "versions": versions}


# ----------------------------------------------------------------------
# Image : pixels bruts en lignes entrelacées
# ----------------------------------------------------------------------
def restituer_image(meta, recuperees, perdus):
    infos, k = meta["image"], meta["parametres"]["k"]
    hauteur, octets_par_ligne = infos["hauteur"], infos["octets_par_ligne"]
    pixels = decoupage.assembler_lignes(recuperees, k, hauteur, octets_par_ligne)
    lignes = decoupage.lignes_perdues(perdus, k, hauteur)
    statut, pourcentage = statut_et_pourcentage(meta, pixels, len(lignes) * octets_par_ligne)

    resultat = {"statut": statut, "pourcentage_recupere": pourcentage,
                "lignes_perdues": decoupage.plages_de_lignes(lignes),
                "nb_lignes_perdues": len(lignes), "versions": {}}
    if statut == "intact":
        resultat["versions"]["fichier"] = images.vers_png(images.pixels_vers_image(pixels, infos))
    elif statut == "degrade":
        interpolee = images.interpoler_lignes(pixels, octets_par_ligne, lignes)
        png_interpolee = images.vers_png(images.pixels_vers_image(interpolee, infos))
        resultat["versions"] = {
            "fichier": png_interpolee,          # la meilleure version disponible
            "brute": images.vers_png(images.pixels_vers_image(pixels, infos)),
            "interpolee": png_interpolee,
        }
    return resultat


# ----------------------------------------------------------------------
# Noms proposés au téléchargement
# ----------------------------------------------------------------------
def nom_et_type(meta, version):
    """(nom de fichier, type MIME) d'une version restituée."""
    base, extension = os.path.splitext(meta["nom"])
    if meta["image"]:
        suffixe = "" if version == "fichier" else f".{version}"
        return f"{base}{suffixe}.png", "image/png"
    return f"{base}{extension}", meta["type_mime"] or "application/octet-stream"
