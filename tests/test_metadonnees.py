"""
Partie 3 : métadonnées écrites par le central AVANT tout envoi aux nœuds,
et découpage des images en pixels bruts entrelacés.

Lancer depuis la racine du projet :  python -m pytest tests -q
"""

import hashlib
import json
import os

import pytest

from conftest import image_test
from decoupage import decouper_contigu, decouper_lignes

CHAMPS_OBLIGATOIRES = {"id", "nom", "taille", "sha256", "type_mime", "algorithme", "parametres",
                       "decoupage", "taille_morceau", "padding", "image", "morceaux",
                       "date_ecriture", "complet"}


def lire_json(chemin):
    with open(chemin, encoding="utf-8") as fichier:
        return json.load(fichier)


@pytest.mark.parametrize("algo", ["rs", "lrc"])
def test_metadonnees_ecrites_avant_le_premier_envoi(central, algo):
    """Au moment du tout premier PUT vers un nœud, le JSON doit déjà exister."""
    vu_avant_envoi = []

    def verifier(noeud, nom_morceau):
        if vu_avant_envoi:
            return
        id_fichier = nom_morceau.split(".")[0]
        chemin = os.path.join(central.dossier, f"{id_fichier}.json")
        assert os.path.exists(chemin), "métadonnées absentes au moment de l'envoi"
        vu_avant_envoi.append(lire_json(chemin))

    central.reseau.avant_chaque_envoi = verifier
    reponse = central.envoyer(b"Bonjour les noeuds ! " * 20, "salut.txt", algo)
    assert reponse.status_code == 201

    meta_avant = vu_avant_envoi[0]
    assert meta_avant["complet"] is False
    assert not any(m["confirme"] for m in meta_avant["morceaux"])
    assert CHAMPS_OBLIGATOIRES <= set(meta_avant)
    # Après l'envoi, tout est confirmé.
    assert central.module.metadonnees.lire(reponse.json["id"])["complet"] is True


def test_contenu_des_metadonnees_d_un_texte(central):
    contenu = b"abcdefghij" * 101                      # 1010 octets : 1010 = 6 x 169 - 4
    reponse = central.envoyer(contenu, "texte.txt", "lrc")
    meta = central.client.get(f"/metadonnees/{reponse.json['id']}").json

    assert meta["nom"] == "texte.txt"
    assert meta["taille"] == 1010
    assert meta["sha256"] == hashlib.sha256(contenu).hexdigest()
    assert meta["type_mime"] == "text/plain"
    assert meta["algorithme"] == "lrc"
    assert meta["parametres"] == {"k": 6, "l": 2, "r": 2}
    assert meta["decoupage"] == "contigu"
    assert (meta["taille_morceau"], meta["padding"]) == (169, 4)
    assert meta["image"] is None
    assert [m["nom"] for m in meta["morceaux"]] == ["D1", "D2", "D3", "D4", "D5", "D6",
                                                    "P1", "P2", "Q1", "Q2"]

    # Placement : le morceau i est sur noeud(i+1), avec le hash annoncé.
    for morceau in meta["morceaux"]:
        assert morceau["noeud"] == f"noeud{morceau['index'] + 1}"
        stocke = central.reseau.disques[morceau["noeud"]][f"{meta['id']}.morceau{morceau['index']}"]
        assert hashlib.sha256(stocke).hexdigest() == morceau["sha256"]

    # Code systématique : D1..D6 sont les données brutes, sans transformation.
    donnees, _taille, _padding = decouper_contigu(contenu, 6)
    for i in range(6):
        assert central.reseau.disques[f"noeud{i + 1}"][f"{meta['id']}.morceau{i}"] == donnees[i]


def test_une_image_est_stockee_en_pixels_bruts_entrelaces(central):
    png, image = image_test(largeur=40, hauteur=30)
    reponse = central.envoyer(png, "degrade.png", "rs")
    meta = central.module.metadonnees.lire(reponse.json["id"])

    assert meta["decoupage"] == "lignes_entrelacees"
    assert meta["type_mime"] == "image/png"
    assert meta["image"] == {"format": "PNG", "largeur": 40, "hauteur": 30,
                             "mode": "RGB", "octets_par_ligne": 120}
    assert meta["taille_donnees"] == 40 * 30 * 3
    assert meta["sha256_donnees"] == hashlib.sha256(image.tobytes()).hexdigest()

    # D1 contient les lignes 0, 6, 12, 18, 24 des pixels bruts (pas le PNG).
    pixels = image.tobytes()
    d1 = central.reseau.disques["noeud1"][f"{meta['id']}.morceau0"]
    attendu = b"".join(pixels[y * 120:(y + 1) * 120] for y in (0, 6, 12, 18, 24))
    assert d1 == attendu
    assert d1 == decouper_lignes(pixels, 120, 6)[0][0]


def test_pas_complet_si_un_noeud_ne_confirme_pas(central):
    central.reseau.tuer(3)
    reponse = central.envoyer(b"x" * 600, "a.bin")
    assert reponse.status_code == 201
    assert reponse.json["noeuds_en_echec"] == ["noeud3"]
    meta = central.module.metadonnees.lire(reponse.json["id"])
    assert meta["complet"] is False
    assert [m["index"] for m in meta["morceaux"] if not m["confirme"]] == [2]


def test_image_trop_grande_refusee(central, monkeypatch):
    monkeypatch.setattr(central.module.metadonnees, "TAILLE_MAX_PIXELS", 1000)
    png, _image = image_test(largeur=40, hauteur=30)
    reponse = central.envoyer(png, "grande.png")
    assert reponse.status_code == 413
    assert os.listdir(central.dossier) == []          # rien d'écrit, rien d'envoyé
    assert not any(methode == "PUT" for methode, _n, _c in central.reseau.requetes)


def test_liste_des_fichiers_ignore_les_metriques(central):
    central.envoyer(b"un", "un.txt")
    central.envoyer(b"deux", "deux.txt", "lrc")
    assert os.path.exists(os.path.join(central.dossier, "metriques.json"))
    noms = sorted(f["nom"] for f in central.client.get("/fichiers").json)
    assert noms == ["deux.txt", "un.txt"]


def test_algorithme_inconnu(central):
    assert central.envoyer(b"x", "x.bin", "raid5").status_code == 400


@pytest.mark.parametrize("type_envoye", [None, "application/x-www-form-urlencoded", "application/pdf"])
def test_envoi_en_corps_brut_comme_curl(central, type_envoye):
    """curl --data-binary envoie le corps en x-www-form-urlencoded : il ne doit pas être perdu."""
    contenu = b"%PDF-1.4 contenu=binaire&a=b \x00\x01\x02" * 10
    entetes = {"Content-Type": type_envoye} if type_envoye else {}
    reponse = central.client.post("/fichier?algo=rs&nom=rapport.pdf", data=contenu, headers=entetes)
    meta = central.module.metadonnees.lire(reponse.json["id"])
    assert meta["taille"] == len(contenu)
    assert meta["sha256"] == hashlib.sha256(contenu).hexdigest()
    assert meta["type_mime"] == "application/pdf"            # deviné par l'extension si imprécis
