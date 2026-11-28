"""
Benchmark Reed-Solomon RS(6, 4) contre LRC(6, 2, 2), sans Docker.

    python benchmark.py            # 1 Ko, 1 Mo et 10 Mo (environ 2 minutes)
    python benchmark.py --rapide   # sans le fichier de 10 Mo

Ce qui est mesuré, pour chaque code et chaque taille de fichier :
    - le surcoût de stockage ;
    - le temps d'encodage ;
    - le temps de décodage quand le morceau D1 est perdu ;
    - la réparation de D1 : temps, morceaux lus, octets lus ;
puis un Monte Carlo : 1000 essais avec 1, 2, 3, 4 et 5 pannes tirées au
hasard, pour estimer le taux de récupération de chaque code.

Sorties : resultats.csv et trois graphiques PNG (benchmark_*.png).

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

from codage import ALGORITHMES, ErreurDecodage, fabrique_codage, proprietes_theoriques

TAILLES = {"1 Ko": 1024, "1 Mo": 1024 ** 2, "10 Mo": 10 * 1024 ** 2}
NB_ESSAIS = 1000
PANNES_TESTEES = [1, 2, 3, 4, 5]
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
    """Même découpage que le central : k morceaux égaux, padding de zéros."""
    taille_morceau = max(1, -(-len(contenu) // k))
    contenu = contenu + bytes(taille_morceau * k - len(contenu))
    return [contenu[i * taille_morceau:(i + 1) * taille_morceau] for i in range(k)]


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
# 2. Monte Carlo : taux de récupération selon le nombre de pannes
# ----------------------------------------------------------------------
def monte_carlo():
    """
    Pour chaque nombre de pannes, NB_ESSAIS tirages de nœuds en panne. Le
    même tirage est appliqué aux deux codes. Un essai réussit si le
    décodage redonne exactement le fichier (vérification par SHA-256).
    """
    generateur = random.Random(GRAINE)
    codages = {algo: fabrique_codage(algo) for algo in ALGORITHMES}
    n = codages["rs"].n
    taux = {algo: {} for algo in ALGORITHMES}

    for nb_pannes in PANNES_TESTEES:
        reussites = {algo: 0 for algo in ALGORITHMES}
        for _ in range(NB_ESSAIS):
            pannes = set(generateur.sample(range(n), nb_pannes))
            contenu = generateur.randbytes(TAILLE_MONTE_CARLO)
            for algo, codage in codages.items():
                donnees = decouper(contenu, codage.k)
                morceaux = codage.encoder(donnees)
                survivants = {i: morceaux[i] for i in range(n) if i not in pannes}
                try:
                    donnees_lues, _nb = codage.decoder(survivants)
                except ErreurDecodage:
                    continue
                if sha256(donnees_lues) == sha256(donnees):
                    reussites[algo] += 1
        for algo in ALGORITHMES:
            taux[algo][nb_pannes] = reussites[algo] / NB_ESSAIS
        afficher(f"  {nb_pannes} panne(s) : " + ", ".join(
            f"{algo.upper()} {taux[algo][nb_pannes]:.1%}" for algo in ALGORITHMES))
    return taux


# ----------------------------------------------------------------------
# 3. Sorties : CSV et graphiques
# ----------------------------------------------------------------------
def ecrire_csv(performances, taux_monte_carlo, theorie):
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
        for nb_pannes, taux in taux_monte_carlo[algo].items():
            lignes.append((algo, "taux_recuperation_monte_carlo", f"{nb_pannes} pannes", taux, "fraction"))
            lignes.append((algo, "taux_recuperation_exact", f"{nb_pannes} pannes",
                           round(theorie[algo]["taux_recuperation"][nb_pannes], 4), "fraction"))

    with open(FICHIER_CSV, "w", newline="", encoding="utf-8") as fichier:
        ecrivain = csv.writer(fichier)
        ecrivain.writerow(["algorithme", "mesure", "parametre", "valeur", "unite"])
        ecrivain.writerows(lignes)
    afficher(f"  {FICHIER_CSV} : {len(lignes)} lignes")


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


def graphique_survie(taux_monte_carlo):
    figure, axe = plt.subplots(figsize=(8, 4))
    categories = [f"{p} panne{'s' if p > 1 else ''}" for p in PANNES_TESTEES]
    valeurs = {algo: [taux_monte_carlo[algo][p] * 100 for p in PANNES_TESTEES] for algo in ALGORITHMES}
    barres_groupees(axe, categories, valeurs, lambda v: f"{v:.0f} %")
    preparer_axes(axe, f"Taux de récupération, Monte Carlo ({NB_ESSAIS} essais par colonne, plus haut = mieux)", "%")
    axe.set_ylim(0, 112)
    axe.legend(frameon=False, loc="upper right")
    enregistrer(figure, "benchmark_survie.png")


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

    afficher(f"\n3) Monte Carlo ({NB_ESSAIS} essais par nombre de pannes)")
    taux = monte_carlo()

    afficher("\n4) Sorties")
    ecrire_csv(performances, taux, theorie)
    graphique_temps(performances)
    graphique_reparation(performances)
    graphique_survie(taux)


if __name__ == "__main__":
    # Accents corrects même dans une console Windows.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
