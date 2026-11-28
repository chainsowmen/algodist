"""
Benchmark Reed-Solomon RS(6, 4) contre LRC(6, 2, 2), sans Docker.

    python benchmark.py            # 1 Ko, 1 Mo et 10 Mo (environ 2 minutes)
    python benchmark.py --rapide   # sans le fichier de 10 Mo

Ce qui est mesuré, pour chaque code et chaque taille de fichier :
    - le surcoût de stockage ;
    - le temps d'encodage ;
    - le temps de décodage quand le morceau D1 est perdu ;
    - la réparation de D1 : temps, morceaux lus, octets lus ;
puis un Monte Carlo : 1000 essais pour chaque nombre de pannes de 1 à 8
(pannes tirées au hasard), qui mesure :
    - le taux de récupération complète ;
    - le pourcentage moyen récupéré (mode dégradé, voir codage.decoder_partiel) ;
    - pour une image test, le PSNR entre l'original et l'image reconstruite,
      avec les lignes perdues en noir ("brute") ou interpolées.

Sorties : resultats.csv, des graphiques PNG (benchmark_*.png), l'image
test (image_test.png) et un exemple de reconstruction (exemple_degrade.png).

Pour être juste, les deux codes reçoivent exactement les mêmes données et,
dans le Monte Carlo, exactement les mêmes pannes (même tirage).
"""

import argparse
import csv
import hashlib
import random
import sys
import time

import matplotlib
matplotlib.use("Agg")            # pas de fenêtre : on enregistre des PNG
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

from PIL import Image, ImageDraw

import decoupage
from codage import ALGORITHMES, fabrique_codage, proprietes_theoriques
from images import interpoler_lignes, psnr

TAILLES = {"1 Ko": 1024, "1 Mo": 1024 ** 2, "10 Mo": 10 * 1024 ** 2}
NB_ESSAIS = 1000
PANNES_TESTEES = [1, 2, 3, 4, 5, 6, 7, 8]
TAILLE_IMAGE = (192, 128)        # largeur, hauteur de l'image test
FICHIER_IMAGE = "image_test.png"
PANNES_EXEMPLE = (0, 1, 3, 8, 9)  # D1, D2, D4 + 2 parités globales : 5 pannes
TAILLE_MONTE_CARLO = 600         # petits fichiers : on teste la logique, pas la vitesse
GRAINE = 2026                    # mêmes résultats à chaque exécution
FICHIER_CSV = "resultats.csv"
INDEX_D1 = 0

# Couleurs (les mêmes que la page « Comparaison » du site)
COULEURS = {"rs": "#257de0", "lrc": "#f47230"}
NOMS = {"rs": "Reed-Solomon RS(6, 4)", "lrc": "LRC(6, 2, 2)"}
TEXTE, TEXTE_2, GRILLE = "#191919", "#666666", "#e2e2de"


# ----------------------------------------------------------------------
# Outils
# ----------------------------------------------------------------------
def decouper(contenu, k):
    """Même découpage que le central (decoupage.py) : k morceaux égaux, padding de zéros."""
    return decoupage.decouper_contigu(contenu, k)[0]


def chronometrer(fonction, *arguments):
    """Renvoie (résultat de la fonction, durée en secondes)."""
    debut = time.perf_counter()
    resultat = fonction(*arguments)
    return resultat, time.perf_counter() - debut


def sha256(morceaux):
    return hashlib.sha256(b"".join(morceaux)).hexdigest()


def afficher(texte):
    print(texte, flush=True)


# ----------------------------------------------------------------------
# 1. Performances sur des fichiers de 1 Ko, 1 Mo, 10 Mo
# ----------------------------------------------------------------------
def mesurer_un_fichier(codage, contenu):
    """Encode, décode sans D1, puis répare D1 en ne lisant que le plan."""
    donnees = decouper(contenu, codage.k)
    morceaux, temps_encodage = chronometrer(codage.encoder, donnees)

    sans_d1 = {i: morceaux[i] for i in range(codage.n) if i != INDEX_D1}
    (donnees_lues, _nb), temps_decodage = chronometrer(codage.decoder, sans_d1)
    if sha256(donnees_lues) != sha256(donnees):
        raise AssertionError(f"{codage.nom} : le décodage ne redonne pas le fichier")

    # Réparation : on ne fournit QUE les morceaux du plan, comme le central.
    plan = codage.plan_lecture(sans_d1.keys(), [INDEX_D1])
    lus = {i: morceaux[i] for i in plan}
    (morceau, nb_lus), temps_reparation = chronometrer(codage.reconstruire_morceau, lus, INDEX_D1)
    if morceau != morceaux[INDEX_D1]:
        raise AssertionError(f"{codage.nom} : D1 mal reconstruit")

    return {"temps_encodage": temps_encodage, "temps_decodage_1_panne": temps_decodage,
            "temps_reparation_1_panne": temps_reparation,
            "lectures_reparation_1_panne": nb_lus,
            "octets_lus_reparation_1_panne": nb_lus * len(morceau)}


def mesurer_performances(tailles):
    generateur = random.Random(GRAINE)
    resultats = {algo: {} for algo in ALGORITHMES}
    for nom_taille, taille in tailles.items():
        contenu = generateur.randbytes(taille)          # même fichier pour les deux codes
        for algo in ALGORITHMES:
            afficher(f"  {nom_taille:>5} | {algo.upper():<3} | encodage, décodage, réparation...")
            resultats[algo][nom_taille] = mesurer_un_fichier(fabrique_codage(algo), contenu)
            r = resultats[algo][nom_taille]
            afficher(f"        -> encodage {r['temps_encodage']:.3f} s, décodage {r['temps_decodage_1_panne']:.3f} s, "
                     f"réparation {r['temps_reparation_1_panne']:.3f} s "
                     f"({r['lectures_reparation_1_panne']} morceaux lus)")
    return resultats


# ----------------------------------------------------------------------
# 2. Monte Carlo : taux de récupération et pourcentage récupéré
# ----------------------------------------------------------------------
def un_essai_fichier(codage, contenu, pannes):
    """
    Renvoie (récupération complète ?, pourcentage d'octets utiles retrouvés).
    Les octets retrouvés sont comparés à l'original : un octet faux ferait
    échouer le benchmark (AssertionError), pas seulement baisser le score.
    """
    donnees, taille_morceau, _padding = decoupage.decouper_contigu(contenu, codage.k)
    morceaux = codage.encoder(donnees)
    survivants = {i: morceaux[i] for i in range(codage.n) if i not in pannes}
    recuperees = codage.decoder_partiel(survivants)
    for j, morceau in recuperees.items():
        if morceau != donnees[j]:
            raise AssertionError(f"{codage.nom} : D{j + 1} mal reconstruit avec les pannes {pannes}")
    perdus = [j for j in range(codage.k) if j not in recuperees]
    plages = decoupage.plages_perdues_contigu(perdus, taille_morceau, len(contenu))
    octets_perdus = sum(fin - debut for debut, fin in plages)
    return not octets_perdus, 100 * (len(contenu) - octets_perdus) / len(contenu)


def monte_carlo():
    """
    Pour chaque nombre de pannes, NB_ESSAIS tirages de nœuds en panne. Le
    même tirage (et le même contenu) est appliqué aux deux codes.
    """
    generateur = random.Random(GRAINE)
    codages = {algo: fabrique_codage(algo) for algo in ALGORITHMES}
    n = codages["rs"].n
    taux = {algo: {} for algo in ALGORITHMES}
    pourcentage = {algo: {} for algo in ALGORITHMES}

    for nb_pannes in PANNES_TESTEES:
        resultats = {algo: [] for algo in ALGORITHMES}
        for _ in range(NB_ESSAIS):
            pannes = set(generateur.sample(range(n), nb_pannes))
            contenu = generateur.randbytes(TAILLE_MONTE_CARLO)
            for algo, codage in codages.items():
                resultats[algo].append(un_essai_fichier(codage, contenu, pannes))
        for algo in ALGORITHMES:
            taux[algo][nb_pannes] = sum(complet for complet, _ in resultats[algo]) / NB_ESSAIS
            pourcentage[algo][nb_pannes] = sum(p for _, p in resultats[algo]) / NB_ESSAIS
        afficher(f"  {nb_pannes} panne(s) : " + ", ".join(
            f"{algo.upper()} {taux[algo][nb_pannes]:.1%} complet, "
            f"{pourcentage[algo][nb_pannes]:.1f} % récupéré" for algo in ALGORITHMES))
    return taux, pourcentage


# ----------------------------------------------------------------------
# 3. Image test : PSNR de l'image reconstruite
# ----------------------------------------------------------------------
def creer_image_test():
    """Image synthétique (dégradés, formes, texte) : des lignes voisines se ressemblent, comme une photo."""
    largeur, hauteur = TAILLE_IMAGE
    image = Image.new("RGB", TAILLE_IMAGE)
    dessin = ImageDraw.Draw(image)
    for y in range(hauteur):
        dessin.line([(0, y), (largeur - 1, y)],
                    fill=(40 + y * 180 // hauteur, 90 + y // 2, 230 - y * 150 // hauteur))
    dessin.ellipse([60, 20, 150, 100], fill=(245, 205, 60))
    dessin.rectangle([12, 70, 52, 122], fill=(35, 110, 60))
    dessin.polygon([(150, 120), (185, 50), (190, 120)], fill=(120, 60, 140))
    dessin.text((70, 108), "RS / LRC", fill=(255, 255, 255))
    image.save(FICHIER_IMAGE)
    return image


class ReconstructeurImage:
    """
    Reconstruit l'image test d'après les pannes, avec un cache.

    Le résultat ne dépend que de l'ENSEMBLE des morceaux de données
    retrouvés (au plus 2^6 = 64 cas), pas du tirage lui-même : on décode
    réellement (decoder_partiel) la première fois qu'un cas se présente,
    puis on réutilise son PSNR. Sans ce cache, 16 000 décodages d'image
    en Python pur prendraient des dizaines de minutes.
    """

    def __init__(self, codage, image):
        self.codage = codage
        self.pixels = image.tobytes()
        self.hauteur = image.height
        self.octets_par_ligne = len(self.pixels) // image.height
        donnees, _taille, _padding = decoupage.decouper_lignes(self.pixels, self.octets_par_ligne, codage.k)
        self.morceaux = codage.encoder(donnees)
        self.cache = {}

    def reconstruire(self, pannes):
        """Renvoie (pixels avec les lignes perdues en noir, pixels interpolés)."""
        survivants = {i: self.morceaux[i] for i in range(self.codage.n) if i not in pannes}
        recuperees = self.codage.decoder_partiel(survivants)
        perdus = [j for j in range(self.codage.k) if j not in recuperees]
        brute = decoupage.assembler_lignes(recuperees, self.codage.k, self.hauteur, self.octets_par_ligne)
        lignes = decoupage.lignes_perdues(perdus, self.codage.k, self.hauteur)
        return brute, interpoler_lignes(brute, self.octets_par_ligne, lignes)

    def psnr(self, pannes):
        """(PSNR brute, PSNR interpolée) en dB ; infini si l'image est intacte."""
        survivants = set(range(self.codage.n)) - set(pannes)
        cle = tuple(self.codage.donnees_recuperables(survivants))
        if cle not in self.cache:
            brute, interpolee = self.reconstruire(pannes)
            self.cache[cle] = (psnr(self.pixels, brute), psnr(self.pixels, interpolee))
        return self.cache[cle]


def moyenne_finie(valeurs):
    """Moyenne des PSNR des essais NON intacts (un PSNR infini n'a pas de moyenne)."""
    finies = [v for v in valeurs if v != float("inf")]
    return sum(finies) / len(finies) if finies else None


def texte_psnr(valeur):
    return "intact" if valeur is None else f"{valeur:.1f} dB"


def monte_carlo_image(image):
    generateur = random.Random(GRAINE + 1)
    reconstructeurs = {algo: ReconstructeurImage(fabrique_codage(algo), image) for algo in ALGORITHMES}
    n = reconstructeurs["rs"].codage.n
    resultats = {algo: {} for algo in ALGORITHMES}
    for nb_pannes in PANNES_TESTEES:
        essais = {algo: [] for algo in ALGORITHMES}
        for _ in range(NB_ESSAIS):
            pannes = generateur.sample(range(n), nb_pannes)
            for algo, reconstructeur in reconstructeurs.items():
                essais[algo].append(reconstructeur.psnr(pannes))
        for algo in ALGORITHMES:
            resultats[algo][nb_pannes] = {
                "psnr_brute": moyenne_finie([b for b, _ in essais[algo]]),
                "psnr_interpolee": moyenne_finie([i for _, i in essais[algo]]),
                "part_intacte": sum(b == float("inf") for b, _ in essais[algo]) / NB_ESSAIS,
            }
        afficher(f"  {nb_pannes} panne(s) : " + ", ".join(
            f"{algo.upper()} {texte_psnr(resultats[algo][nb_pannes]['psnr_brute'])} brute -> "
            f"{texte_psnr(resultats[algo][nb_pannes]['psnr_interpolee'])} interpolée"
            for algo in ALGORITHMES))
    enregistrer_exemple(reconstructeurs["lrc"], image)
    return resultats


def enregistrer_exemple(reconstructeur, image):
    """Original, brute et interpolée côte à côte, pour le README."""
    brute, interpolee = reconstructeur.reconstruire(PANNES_EXEMPLE)
    largeur, hauteur = image.size
    montage = Image.new("RGB", (3 * largeur + 20, hauteur), "white")
    for position, pixels in enumerate((image.tobytes(), brute, interpolee)):
        montage.paste(Image.frombytes("RGB", image.size, pixels), (position * (largeur + 10), 0))
    montage.save("exemple_degrade.png")
    afficher("  exemple_degrade.png (LRC, pannes D1, D2, D4, Q1, Q2)")


# ----------------------------------------------------------------------
# 4. Sorties : CSV et graphiques
# ----------------------------------------------------------------------
def ecrire_csv(performances, monte_carlo_fichiers, resultats_image, theorie):
    """Format "long" : une ligne par valeur, facile à relire dans un tableur."""
    lignes = []
    for algo in ALGORITHMES:
        lignes.append((algo, "surcout", "", round(theorie[algo]["surcout"], 4), "x"))
        lignes.append((algo, "tolerance_garantie", "", theorie[algo]["tolerance_garantie"], "pannes"))
        lignes.append((algo, "lectures_reparation_1_panne_moyenne", "10 morceaux possibles",
                       theorie[algo]["lectures_reparation_1_panne"], "morceaux"))
        for nom_taille, mesures in performances[algo].items():
            for mesure, valeur in mesures.items():
                unite = "s" if mesure.startswith("temps") else (
                    "octets" if mesure.startswith("octets") else "morceaux")
                lignes.append((algo, mesure, nom_taille,
                               round(valeur, 6) if unite == "s" else valeur, unite))
        taux, pourcentage = monte_carlo_fichiers
        for nb_pannes in PANNES_TESTEES:
            pannes = f"{nb_pannes} pannes"
            image = resultats_image[algo][nb_pannes]
            lignes += [
                (algo, "taux_recuperation_monte_carlo", pannes, taux[algo][nb_pannes], "fraction"),
                (algo, "taux_recuperation_exact", pannes,
                 round(theorie[algo]["taux_recuperation"][nb_pannes], 4), "fraction"),
                (algo, "pourcentage_recupere_monte_carlo", pannes, round(pourcentage[algo][nb_pannes], 2), "%"),
                (algo, "pourcentage_recupere_exact", pannes,
                 round(100 * theorie[algo]["pourcentage_recupere"][nb_pannes], 2), "%"),
                (algo, "image_part_intacte", pannes, image["part_intacte"], "fraction"),
                (algo, "image_psnr_brute", pannes, arrondi(image["psnr_brute"]), "dB"),
                (algo, "image_psnr_interpolee", pannes, arrondi(image["psnr_interpolee"]), "dB"),
            ]

    with open(FICHIER_CSV, "w", newline="", encoding="utf-8") as fichier:
        ecrivain = csv.writer(fichier)
        ecrivain.writerow(["algorithme", "mesure", "parametre", "valeur", "unite"])
        ecrivain.writerows(lignes)
    afficher(f"  {FICHIER_CSV} : {len(lignes)} lignes")


def arrondi(valeur):
    """PSNR arrondi ; vide dans le CSV si tous les essais étaient intacts."""
    return "" if valeur is None else round(valeur, 2)


def preparer_axes(axe, titre, unite):
    """Style commun : grille horizontale discrète, pas de cadre inutile."""
    axe.set_title(titre, loc="left", fontsize=11, color=TEXTE, fontweight="bold")
    axe.set_ylabel(unite, color=TEXTE_2)
    axe.grid(axis="y", color=GRILLE, linewidth=0.8)
    axe.set_axisbelow(True)
    for cote in ("top", "right", "left"):
        axe.spines[cote].set_visible(False)
    axe.spines["bottom"].set_color(GRILLE)
    axe.tick_params(colors=TEXTE_2, length=0)


def barres_groupees(axe, categories, valeurs_par_algo, format_etiquette, etiquettes=True):
    """Une barre par code et par catégorie, valeur écrite au-dessus (en couleur de texte)."""
    largeur = 0.36
    positions = range(len(categories))
    for decalage, algo in zip((-largeur / 2, largeur / 2), ALGORITHMES):
        x = [p + decalage for p in positions]
        barres = axe.bar(x, valeurs_par_algo[algo], width=largeur * 0.92,
                         color=COULEURS[algo], label=NOMS[algo])
        if etiquettes:
            axe.bar_label(barres, labels=[format_etiquette(v) for v in valeurs_par_algo[algo]],
                          padding=2, fontsize=8, color=TEXTE)
    axe.set_xticks(list(positions), categories)


def format_duree(secondes):
    if secondes < 0.001:
        return f"{secondes * 1e6:.0f} µs"
    if secondes < 1:
        return f"{secondes * 1000:.0f} ms"
    return f"{secondes:.1f} s"


def graphique_temps(performances):
    tailles = list(performances["rs"])
    figure, axes = plt.subplots(1, 3, figsize=(13, 4.2))
    mesures = [("temps_encodage", "Encodage"),
               ("temps_decodage_1_panne", "Décodage (D1 perdu)"),
               ("temps_reparation_1_panne", "Réparation de D1")]
    for axe, (mesure, titre) in zip(axes, mesures):
        valeurs = {algo: [performances[algo][t][mesure] for t in tailles] for algo in ALGORITHMES}
        barres_groupees(axe, tailles, valeurs, format_duree)
        axe.set_yscale("log")        # de 1 Ko à 10 Mo : 4 ordres de grandeur
        axe.yaxis.set_major_formatter(FuncFormatter(lambda v, _position: format_duree(v)))
        preparer_axes(axe, titre, "durée (échelle log)")
    figure.legend(*axes[0].get_legend_handles_labels(), frameon=False, loc="lower center", ncol=2)
    figure.suptitle("Temps de calcul (Python pur, plus bas = mieux)", x=0.01, ha="left", color=TEXTE)
    enregistrer(figure, "benchmark_temps.png", marge_bas=0.08)


def graphique_reparation(performances):
    taille = list(performances["rs"])[-1]           # le plus gros fichier
    figure, (axe_lus, axe_octets) = plt.subplots(1, 2, figsize=(9, 4))
    lus = {algo: [performances[algo][taille]["lectures_reparation_1_panne"]] for algo in ALGORITHMES}
    octets = {algo: [performances[algo][taille]["octets_lus_reparation_1_panne"] / 1024 ** 2]
              for algo in ALGORITHMES}
    barres_groupees(axe_lus, ["Réparer D1"], lus, lambda v: f"{v} morceaux")
    preparer_axes(axe_lus, "Morceaux lus", "morceaux")
    barres_groupees(axe_octets, ["Réparer D1"], octets, lambda v: f"{v:.2f} Mo")
    preparer_axes(axe_octets, "Octets lus sur le réseau", "Mo")
    for axe in (axe_lus, axe_octets):
        axe.set_xlim(-0.9, 0.9)      # une seule catégorie : sinon les barres remplissent tout
        axe.set_ylim(0, axe.get_ylim()[1] * 1.12)
    figure.legend(*axe_lus.get_legend_handles_labels(), frameon=False,
                  loc="lower center", ncol=2)
    figure.suptitle(f"Coût de réparation d'une panne (fichier de {taille}, plus bas = mieux)",
                    x=0.01, ha="left", color=TEXTE)
    enregistrer(figure, "benchmark_reparation.png", marge_bas=0.1)   # place pour la légende


CATEGORIES_PANNES = [str(p) for p in PANNES_TESTEES]


def graphique_pourcentages(valeurs, titre, nom_fichier):
    """Un pourcentage par code et par nombre de pannes (1 à 8)."""
    figure, axe = plt.subplots(figsize=(11, 4))
    barres_groupees(axe, CATEGORIES_PANNES, valeurs, lambda v: f"{v:.0f}")
    preparer_axes(axe, titre, "%")
    axe.set_xlabel("nombre de nœuds en panne", color=TEXTE_2)
    axe.set_ylim(0, 112)
    axe.legend(frameon=False, loc="upper right")
    enregistrer(figure, nom_fichier)


def graphique_survie(taux):
    valeurs = {algo: [taux[algo][p] * 100 for p in PANNES_TESTEES] for algo in ALGORITHMES}
    graphique_pourcentages(valeurs, f"Récupération COMPLÈTE du fichier, Monte Carlo "
                           f"({NB_ESSAIS} essais par colonne, plus haut = mieux)", "benchmark_survie.png")


def graphique_degrade(pourcentage):
    valeurs = {algo: [pourcentage[algo][p] for p in PANNES_TESTEES] for algo in ALGORITHMES}
    graphique_pourcentages(valeurs, "Pourcentage moyen des octets récupérés, mode dégradé compris "
                           "(plus haut = mieux)", "benchmark_degrade.png")


def graphique_psnr(resultats_image):
    """PSNR moyen des essais non intacts : lignes noires (pointillés) contre interpolées (trait plein)."""
    figure, axe = plt.subplots(figsize=(9, 4))
    for algo in ALGORITHMES:
        for mesure, style, libelle in (("psnr_interpolee", "-", "interpolée"), ("psnr_brute", ":", "brute")):
            points = [(p, resultats_image[algo][p][mesure]) for p in PANNES_TESTEES
                      if resultats_image[algo][p][mesure] is not None]
            axe.plot([p for p, _ in points], [v for _, v in points], style, marker="o",
                     color=COULEURS[algo], label=f"{NOMS[algo]}, {libelle}")
    preparer_axes(axe, "PSNR de l'image reconstruite (essais non intacts, plus haut = mieux)", "dB")
    axe.set_xlabel("nombre de nœuds en panne", color=TEXTE_2)
    axe.set_xticks(PANNES_TESTEES)
    axe.set_ylim(0, 36)
    # Entre les deux familles de courbes (5-10 dB et 23-33 dB), il y a de la place.
    axe.legend(frameon=False, fontsize=8, loc="center right")
    enregistrer(figure, "benchmark_psnr.png")


def enregistrer(figure, nom, marge_bas=0.0):
    figure.tight_layout(rect=(0, marge_bas, 1, 1))
    figure.savefig(nom, dpi=130, facecolor="white")
    plt.close(figure)
    afficher(f"  {nom}")


# ----------------------------------------------------------------------
def main():
    analyseur = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    analyseur.add_argument("--rapide", action="store_true", help="sans le fichier de 10 Mo")
    options = analyseur.parse_args()
    tailles = {k: v for k, v in TAILLES.items() if not (options.rapide and k == "10 Mo")}

    afficher("1) Propriétés exactes (toutes les combinaisons de pannes)")
    theorie = {algo: proprietes_theoriques(fabrique_codage(algo)) for algo in ALGORITHMES}
    for algo in ALGORITHMES:
        t = theorie[algo]
        afficher(f"  {NOMS[algo]:<22} surcoût x{t['surcout']:.2f}, tolère {t['tolerance_garantie']} pannes "
                 f"quelconques, réparer 1 panne = {t['lectures_reparation_1_panne']:.1f} lectures en moyenne")

    afficher("\n2) Performances (mêmes fichiers pour les deux codes)")
    performances = mesurer_performances(tailles)

    afficher(f"\n3) Monte Carlo sur des fichiers ({NB_ESSAIS} essais par nombre de pannes)")
    taux, pourcentage = monte_carlo()

    afficher(f"\n4) Monte Carlo sur l'image test {TAILLE_IMAGE[0]}x{TAILLE_IMAGE[1]} ({FICHIER_IMAGE})")
    resultats_image = monte_carlo_image(creer_image_test())

    afficher("\n5) Sorties")
    ecrire_csv(performances, (taux, pourcentage), resultats_image, theorie)
    graphique_temps(performances)
    graphique_reparation(performances)
    graphique_survie(taux)
    graphique_degrade(pourcentage)
    graphique_psnr(resultats_image)


if __name__ == "__main__":
    # Accents corrects même dans une console Windows.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
