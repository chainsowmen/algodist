"""
Métadonnées des fichiers, une par fichier : /meta/<id_fichier>.json.

Pourquoi les écrire AVANT d'envoyer le moindre morceau ? Si le central
s'arrête pendant l'envoi, des morceaux peuvent exister sur les nœuds sans
que personne ne sache comment les relire (quel code, quelle taille
d'origine, quel padding, quelle image...). En écrivant d'abord les
métadonnées avec "complet": false, on sait toujours ce qui a été tenté,
et on ne passe "complet" à true qu'une fois tous les morceaux confirmés.

Exemple (abrégé) :
    {"id": "3f9a1c0b7d2e", "nom": "photo.png", "taille": 48213,
     "sha256": "...", "type_mime": "image/png",
     "algorithme": "lrc", "parametres": {"k": 6, "l": 2, "r": 2},
     "decoupage": "lignes_entrelacees", "taille_donnees": 120000,
     "sha256_donnees": "...", "taille_morceau": 20000, "padding": 0,
     "image": {"format": "PNG", "largeur": 200, "hauteur": 200,
               "mode": "RGB", "octets_par_ligne": 600},
     "morceaux": [{"index": 0, "nom": "D1", "noeud": "noeud1",
                   "sha256": "...", "confirme": true}, ...],
     "date_ecriture": "2026-11-28T14:03:12", "complet": true}

Ce module n'utilise pas Flask : il est testé directement.
"""

import hashlib
import json
import os
import re
import threading
import time
import uuid

import decoupage
import images

DOSSIER_META = os.environ.get("DOSSIER_META", "/meta")
FORMAT_ID = re.compile(r"^[0-9a-f]{12}$")
# Les pixels bruts d'une image sont bien plus gros que le PNG/JPEG, et
# l'encodage est en Python pur (~2 s par Mo) : on fixe une limite.
TAILLE_MAX_PIXELS = 4 * 1024 * 1024

_verrou = threading.Lock()


class ImageTropGrande(ValueError):
    """Les pixels bruts de l'image dépassent TAILLE_MAX_PIXELS."""


def sha256(octets):
    return hashlib.sha256(octets).hexdigest()


# ----------------------------------------------------------------------
# Fichiers JSON
# ----------------------------------------------------------------------
def nouvel_identifiant():
    """12 caractères hexadécimaux : court, sans accent, sûr dans une URL."""
    return uuid.uuid4().hex[:12]


def identifiant_valide(id_fichier):
    return bool(FORMAT_ID.match(id_fichier))


def chemin(id_fichier, dossier=None):
    if not identifiant_valide(id_fichier):
        raise ValueError(f"Identifiant invalide : {id_fichier!r}")
    return os.path.join(dossier or DOSSIER_META, f"{id_fichier}.json")


def ecrire(meta, dossier=None):
    """
    Écriture atomique : on écrit dans un fichier temporaire puis on le
    renomme. Un arrêt brutal ne laisse donc jamais un JSON à moitié écrit.
    """
    destination = chemin(meta["id"], dossier)
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    temporaire = destination + ".tmp"
    with _verrou:
        with open(temporaire, "w", encoding="utf-8") as fichier:
            json.dump(meta, fichier, indent=2, ensure_ascii=False)
        os.replace(temporaire, destination)


def lire(id_fichier, dossier=None):
    """Renvoie les métadonnées, ou None si le fichier est inconnu."""
    if not identifiant_valide(id_fichier):
        return None
    try:
        with open(chemin(id_fichier, dossier), encoding="utf-8") as fichier:
            return json.load(fichier)
    except FileNotFoundError:
        return None


def supprimer(id_fichier, dossier=None):
    """Supprime le JSON du fichier. Renvoie False s'il n'existait pas."""
    try:
        os.remove(chemin(id_fichier, dossier))
        return True
    except (FileNotFoundError, ValueError):
        return False


def lister(dossier=None):
    """Toutes les métadonnées, de la plus récente à la plus ancienne."""
    dossier = dossier or DOSSIER_META
    if not os.path.isdir(dossier):
        return []
    # metriques.json est dans le même dossier : on ne garde que les <id>.json.
    ids = [nom[:-5] for nom in os.listdir(dossier)
           if nom.endswith(".json") and identifiant_valide(nom[:-5])]
    tout = [lire(id_fichier, dossier) for id_fichier in ids]
    return sorted((m for m in tout if m), key=lambda m: m["date_ecriture"], reverse=True)


# ----------------------------------------------------------------------
# Préparation d'un fichier : découpage, encodage, métadonnées
# ----------------------------------------------------------------------
def donnees_a_decouper(contenu):
    """
    Pour une image : les pixels bruts et la description de l'image.
    Pour le reste : le contenu tel quel et None.
    """
    infos_image, pixels = images.analyser_image(contenu)
    if infos_image is None:
        return contenu, None
    if len(pixels) > TAILLE_MAX_PIXELS:
        raise ImageTropGrande(
            f"Image trop grande : {len(pixels) / 1024 / 1024:.1f} Mo de pixels bruts "
            f"(maximum {TAILLE_MAX_PIXELS // 1024 // 1024} Mo). Réduisez ses dimensions.")
    return pixels, infos_image


def decouper(donnees, infos_image, k):
    """Découpage entrelacé par lignes pour une image, contigu sinon."""
    if infos_image is None:
        return decoupage.CONTIGU, decoupage.decouper_contigu(donnees, k)
    resultat = decoupage.decouper_lignes(donnees, infos_image["octets_par_ligne"], k)
    return decoupage.LIGNES_ENTRELACEES, resultat


def preparer(nom, contenu, type_recu, codage, noeuds):
    """
    Renvoie (métadonnées, morceaux codés, temps d'encodage en ms).
    Les métadonnées ont "complet": false et aucun morceau confirmé.
    """
    donnees, infos_image = donnees_a_decouper(contenu)
    methode, (morceaux_donnees, taille_morceau, padding) = decouper(donnees, infos_image, codage.k)

    debut = time.perf_counter()
    morceaux = codage.encoder(morceaux_donnees)
    temps_encodage = round((time.perf_counter() - debut) * 1000, 2)

    type_mime = infos_image.pop("type_mime") if infos_image else type_recu
    meta = {
        "id": nouvel_identifiant(),
        "nom": nom,
        "taille": len(contenu),
        "sha256": sha256(contenu),
        "type_mime": type_mime,
        "algorithme": codage.nom,
        "parametres": codage.parametres(),
        "decoupage": methode,
        "taille_donnees": len(donnees),
        "sha256_donnees": sha256(donnees),
        "taille_morceau": taille_morceau,
        "padding": padding,
        "image": infos_image,
        "morceaux": [{"index": i, "nom": codage.nom_morceau(i), "noeud": noeuds[i],
                      "sha256": sha256(morceau), "confirme": False}
                     for i, morceau in enumerate(morceaux)],
        "date_ecriture": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "complet": False,
    }
    return meta, morceaux, temps_encodage


def confirmer(meta, index_confirmes):
    """Marque des morceaux comme stockés ; le fichier est complet quand ils le sont tous."""
    for index in index_confirmes:
        meta["morceaux"][index]["confirme"] = True
    meta["complet"] = all(m["confirme"] for m in meta["morceaux"])
    return meta


def resume(meta):
    """Ce qu'affiche la liste des fichiers (sans les hashs des morceaux)."""
    return {cle: meta[cle] for cle in ("id", "nom", "taille", "type_mime", "algorithme",
                                       "parametres", "decoupage", "image",
                                       "date_ecriture", "complet")}
