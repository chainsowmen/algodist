"""
Partie 4 : lecture en mode dégradé (plus de pannes que la tolérance).

Ce qu'on vérifie :
- au-delà de la tolérance, le fichier n'est PAS perdu tant qu'un morceau
  de données survit, et les octets survivants sont exacts ;
- une image reconstruite a les bonnes dimensions et le bon mode ;
- de bout en bout, avec le central et des nœuds simulés.

Lancer depuis la racine du projet :  python -m pytest tests -q
"""

import io
import itertools
import random

import pytest
from PIL import Image

import restitution                      # central/restitution.py (voir conftest.py)
from codage import ALGORITHMES, fabrique_codage
from conftest import image_test
from decoupage import decouper_contigu, decouper_lignes
from images import interpoler_lignes, psnr

K = 6


def meta_contigu(contenu, codage):
    """Les métadonnées minimales dont restituer() a besoin pour un fichier ordinaire."""
    import hashlib
    morceaux, taille_morceau, padding = decouper_contigu(contenu, codage.k)
    meta = {"parametres": codage.parametres(), "decoupage": "contigu",
            "taille_donnees": len(contenu), "taille_morceau": taille_morceau,
            "sha256_donnees": hashlib.sha256(contenu).hexdigest(), "image": None,
            "nom": "essai.bin", "type_mime": "application/octet-stream"}
    return meta, morceaux


# ----------------------------------------------------------------------
# Sans le central : toutes les combinaisons de pannes au-delà de la tolérance
# ----------------------------------------------------------------------
@pytest.mark.parametrize("algo", ALGORITHMES)
def test_au_dela_de_la_tolerance_les_octets_survivants_sont_exacts(algo):
    codage = fabrique_codage(algo)
    contenu = random.Random(5).randbytes(6 * 50 - 7)
    meta, donnees = meta_contigu(contenu, codage)
    morceaux = codage.encoder(donnees)

    for nb_pannes in range(codage.tolerance() + 1, codage.n + 1):
        for pannes in itertools.combinations(range(codage.n), nb_pannes):
            disponibles = {i: morceaux[i] for i in range(codage.n) if i not in pannes}
            recuperees = codage.decoder_partiel(disponibles)
            resultat = restitution.restituer(meta, recuperees)

            donnees_survivantes = [i for i in range(K) if i not in pannes]
            if donnees_survivantes:
                assert resultat["statut"] != "perdu", (algo, pannes)
            if not recuperees:
                assert resultat["statut"] == "perdu"
                continue

            rendu = resultat["versions"]["fichier"]
            assert len(rendu) == len(contenu)
            perdus = [0] * len(contenu)
            for debut, fin in resultat["plages_perdues"]:
                perdus[debut:fin] = [1] * (fin - debut)
                assert rendu[debut:fin] == bytes(fin - debut)        # des zéros
            # Chaque octet hors des plages perdues est exactement l'original.
            assert all(a == b for a, b, p in zip(rendu, contenu, perdus) if not p), (algo, pannes)
            attendu = round(100 * (len(contenu) - sum(perdus)) / len(contenu), 1)
            assert resultat["pourcentage_recupere"] == attendu


def test_perdu_seulement_sans_aucun_morceau_de_donnees():
    codage = fabrique_codage("rs")
    meta, donnees = meta_contigu(b"z" * 120, codage)
    morceaux = codage.encoder(donnees)
    parites_seules = {i: morceaux[i] for i in range(6, 10)}
    resultat = restitution.restituer(meta, codage.decoder_partiel(parites_seules))
    assert resultat["statut"] == "perdu"
    assert resultat["pourcentage_recupere"] == 0
    assert resultat["morceaux_perdus"] == [0, 1, 2, 3, 4, 5]


def test_morceau_de_padding_perdu_reste_intact():
    """3 octets sur 6 morceaux d'1 octet : perdre D5 ou D6 ne perd rien d'utile."""
    codage = fabrique_codage("rs")
    meta, donnees = meta_contigu(b"abc", codage)
    recuperees = {i: donnees[i] for i in range(4)}
    resultat = restitution.restituer(meta, recuperees)
    assert resultat["statut"] == "intact"
    assert resultat["plages_perdues"] == []


# ----------------------------------------------------------------------
# Images
# ----------------------------------------------------------------------
def meta_image(image):
    import hashlib
    pixels = image.tobytes()
    octets_par_ligne = len(pixels) // image.height
    morceaux, taille_morceau, padding = decouper_lignes(pixels, octets_par_ligne, K)
    meta = {"parametres": {"k": K, "m": 4}, "decoupage": "lignes_entrelacees",
            "taille_donnees": len(pixels), "taille_morceau": taille_morceau,
            "sha256_donnees": hashlib.sha256(pixels).hexdigest(), "nom": "photo.png",
            "image": {"format": "PNG", "largeur": image.width, "hauteur": image.height,
                      "mode": image.mode, "octets_par_ligne": octets_par_ligne}}
    return meta, morceaux, pixels


@pytest.mark.parametrize("mode", ["RGB", "L", "RGBA"])
def test_image_degradee_dimensions_et_mode(mode):
    _png, image = image_test(largeur=33, hauteur=25)
    image = image.convert(mode)
    meta, morceaux, pixels = meta_image(image)
    recuperees = {i: morceaux[i] for i in (0, 2, 3, 5)}            # D2 et D5 perdus
    resultat = restitution.restituer(meta, recuperees)

    assert resultat["statut"] == "degrade"
    assert resultat["nb_lignes_perdues"] == len(range(1, 25, 6)) + len(range(4, 25, 6))
    for version in ("brute", "interpolee", "fichier"):
        rendue = Image.open(io.BytesIO(resultat["versions"][version]))
        assert rendue.size == (33, 25)
        assert rendue.mode == mode

    brute = Image.open(io.BytesIO(resultat["versions"]["brute"])).tobytes()
    largeur_ligne = meta["image"]["octets_par_ligne"]
    for y in range(25):
        ligne = slice(y * largeur_ligne, (y + 1) * largeur_ligne)
        if y % 6 in (1, 4):
            assert brute[ligne] == bytes(largeur_ligne)               # ligne perdue = noire
        else:
            assert brute[ligne] == pixels[ligne]                      # ligne survivante exacte


def test_interpolation_meilleure_que_les_lignes_noires():
    _png, image = image_test(largeur=40, hauteur=36)
    meta, morceaux, pixels = meta_image(image)
    resultat = restitution.restituer(meta, {i: morceaux[i] for i in (0, 1, 3, 4)})
    brute = Image.open(io.BytesIO(resultat["versions"]["brute"])).tobytes()
    interpolee = Image.open(io.BytesIO(resultat["versions"]["interpolee"])).tobytes()
    assert psnr(pixels, interpolee) > psnr(pixels, brute) + 10


def test_interpoler_lignes_moyenne_et_bords():
    # 4 lignes d'un octet : 10, ?, 30, ? -> 10, 20, 30, 30 (bord : copie de la voisine)
    resultat = interpoler_lignes(bytes([10, 0, 30, 0]), 1, [1, 3])
    assert list(resultat) == [10, 20, 30, 30]


def test_image_intacte_redonne_les_memes_pixels():
    _png, image = image_test()
    meta, morceaux, pixels = meta_image(image)
    resultat = restitution.restituer(meta, dict(enumerate(morceaux)))
    assert resultat["statut"] == "intact"
    assert Image.open(io.BytesIO(resultat["versions"]["fichier"])).tobytes() == pixels


# ----------------------------------------------------------------------
# De bout en bout : central + nœuds simulés
# ----------------------------------------------------------------------
def lire(central, id_fichier):
    reponse = central.client.get(f"/fichier/{id_fichier}")
    assert reponse.status_code == 200
    return reponse.json


@pytest.mark.parametrize("algo", ALGORITHMES)
def test_scenario_image_2_pannes_puis_5_pannes(central, algo):
    png, image = image_test(largeur=48, hauteur=36)
    id_fichier = central.envoyer(png, "photo.png", algo).json["id"]

    central.reseau.tuer(2, 9)                                  # 2 pannes : intact
    resultat = lire(central, id_fichier)
    assert resultat["statut"] == "intact"
    assert resultat["pourcentage_recupere"] == 100
    fichier = central.client.get(resultat["liens"]["fichier"]).data
    assert Image.open(io.BytesIO(fichier)).tobytes() == image.tobytes()

    central.reseau.tuer(1, 4, 10)                              # 5 pannes : dégradé
    resultat = lire(central, id_fichier)
    assert resultat["statut"] == "degrade"
    assert 0 < resultat["pourcentage_recupere"] < 100
    assert set(resultat["liens"]) == {"fichier", "brute", "interpolee", "original"}
    for version in ("brute", "interpolee", "original"):
        reponse = central.client.get(resultat["liens"][version])
        assert reponse.status_code == 200
        assert reponse.mimetype == "image/png"
        assert Image.open(io.BytesIO(reponse.data)).size == (48, 36)


def test_lrc_recupere_plus_que_rs_au_dela_de_la_tolerance(central):
    """Pannes D1, D2, D4, Q1/P3, Q2/P4 : LRC répare D4 par XOR (D5^D6^P2), RS ne peut rien."""
    png, _image = image_test()
    ids = {algo: central.envoyer(png, f"{algo}.png", algo).json["id"] for algo in ALGORITHMES}
    central.reseau.tuer(1, 2, 4, 9, 10)
    rs, lrc = lire(central, ids["rs"]), lire(central, ids["lrc"])
    assert rs["morceaux_perdus"] == ["D1", "D2", "D4"]
    assert lrc["morceaux_perdus"] == ["D1", "D2"]
    assert lrc["pourcentage_recupere"] > rs["pourcentage_recupere"]


def test_texte_degrade_liste_les_plages_perdues(central):
    contenu = bytes(range(256)) * 4                           # 1024 octets, morceaux de 171
    id_fichier = central.envoyer(contenu, "donnees.bin", "rs").json["id"]
    central.reseau.tuer(2, 3, 7, 8, 9)
    resultat = lire(central, id_fichier)
    assert resultat["statut"] == "degrade"
    assert resultat["plages_perdues"] == [[171, 513]]          # D2 et D3, d'un seul bloc
    rendu = central.client.get(resultat["liens"]["fichier"]).data
    assert rendu[:171] == contenu[:171] and rendu[513:] == contenu[513:]
    assert rendu[171:513] == bytes(342)


def test_perdu_quand_tous_les_noeuds_de_donnees_sont_morts(central):
    id_fichier = central.envoyer(b"secret" * 50, "s.txt", "lrc").json["id"]
    central.reseau.tuer(1, 2, 3, 4, 5, 6)
    resultat = lire(central, id_fichier)
    assert resultat["statut"] == "perdu"
    assert resultat["liens"] == {}


def test_morceau_corrompu_ignore_grace_au_hash(central):
    contenu = b"donnees importantes " * 30
    reponse = central.envoyer(contenu, "c.txt", "rs").json
    nom = f"{reponse['id']}.morceau0"
    central.reseau.disques["noeud1"][nom] = b"X" * len(central.reseau.disques["noeud1"][nom])
    resultat = lire(central, reponse["id"])
    assert resultat["statut"] == "intact"                      # D1 recalculé avec les parités
    assert central.client.get(resultat["liens"]["fichier"]).data == contenu


def test_fichier_inconnu(central):
    assert central.client.get("/fichier/000000000000").status_code == 404
    assert central.client.get("/fichier/pas-un-id").status_code == 404
