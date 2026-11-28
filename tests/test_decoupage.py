"""
Découpage contigu / par lignes entrelacées (decoupage.py), et vérification
rapide que le benchmark mesure ce qu'il prétend mesurer.

Lancer depuis la racine du projet :  python -m pytest tests -q
"""

import random

import pytest

import decoupage
from codage import fabrique_codage


@pytest.mark.parametrize("taille", [0, 1, 5, 6, 7, 1000, 1003])
def test_contigu_aller_retour(taille):
    contenu = random.Random(taille).randbytes(taille)
    morceaux, taille_morceau, padding = decoupage.decouper_contigu(contenu, 6)
    assert len(morceaux) == 6 and all(len(m) == taille_morceau for m in morceaux)
    assert taille_morceau * 6 - padding == taille
    assert decoupage.assembler_contigu(dict(enumerate(morceaux)), 6, taille_morceau, taille) == contenu


def test_plages_perdues_fusionnees_et_sans_padding():
    # 20 octets, morceaux de 4 (dernier morceau : 0 octet utile)
    assert decoupage.plages_perdues_contigu([1, 2, 4], 4, 18) == [[4, 12], [16, 18]]
    assert decoupage.plages_perdues_contigu([5], 4, 18) == []


@pytest.mark.parametrize("hauteur", [1, 5, 6, 7, 25])
def test_lignes_entrelacees_aller_retour(hauteur):
    octets_par_ligne = 3
    pixels = bytes(range(hauteur * octets_par_ligne))
    morceaux, taille_morceau, padding = decoupage.decouper_lignes(pixels, octets_par_ligne, 6)
    assert all(len(m) == taille_morceau for m in morceaux)
    assert taille_morceau * 6 - padding == len(pixels)
    assert decoupage.assembler_lignes(dict(enumerate(morceaux)), 6, hauteur, octets_par_ligne) == pixels


def test_un_morceau_perdu_donne_une_ligne_sur_k():
    assert decoupage.lignes_perdues([2], 6, 20) == [2, 8, 14]
    assert decoupage.lignes_perdues([0, 1], 6, 8) == [0, 1, 6, 7]
    assert decoupage.plages_de_lignes([0, 1, 6, 7]) == [[0, 2], [6, 8]]


def test_benchmark_un_essai():
    import benchmark
    codage = fabrique_codage("rs")
    contenu = bytes(range(60))
    assert benchmark.un_essai_fichier(codage, contenu, {0, 7}) == (True, 100.0)
    # 5 pannes > 4 : RS ne peut rien recalculer, seuls D5 et D6 survivent (20 octets sur 60).
    complet, pourcentage = benchmark.un_essai_fichier(codage, contenu, {0, 1, 2, 3, 9})
    assert not complet
    assert pourcentage == pytest.approx(100 * 20 / 60)


def test_benchmark_psnr_image():
    import benchmark
    from PIL import Image
    image = Image.new("RGB", (30, 24), (100, 150, 200))
    reconstructeur = benchmark.ReconstructeurImage(fabrique_codage("lrc"), image)
    assert reconstructeur.psnr([0, 6]) == (float("inf"), float("inf"))   # tolérées : intacte
    brute, interpolee = reconstructeur.psnr([0, 1, 3, 8, 9])
    assert interpolee > brute                     # image unie : interpolation parfaite
