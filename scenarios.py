"""
Scénarios de test de la simulation distribuée (à lancer depuis la
machine hôte, PAS dans Docker, une fois les conteneurs démarrés).

    docker compose up --build -d
    python scenarios.py

Les pannes sont simulées avec "docker stop" / "docker start" et la perte
de disque avec "docker exec <noeud> rm /data/*". Tous les échanges avec
le système passent par l'API HTTP du central (localhost:8000).

Si la commande docker n'est pas directement "docker" (par exemple sous
Windows avec Docker dans WSL), on peut la changer avec la variable
d'environnement COMMANDE_DOCKER, par ex. "wsl -d kali-linux docker".
"""

import hashlib
import os
import random
import subprocess
import sys
import time
from collections import defaultdict

import matplotlib
matplotlib.use("Agg")            # pas de fenêtre : on enregistre des PNG
import matplotlib.pyplot as plt
import requests

URL_CENTRAL = "http://localhost:8000"
COMMANDE_DOCKER = os.environ.get("COMMANDE_DOCKER", "docker").split()
K, M = 6, 4
NOEUDS = [f"noeud{i}" for i in range(1, K + M + 1)]
NB_ESSAIS = 50
PANNES_MAX_ALEATOIRES = 6

# Couleurs des graphiques
BLEU = "#257de0"
GRIS_ZONE = "#efefef"
TEXTE = "#191919"
TEXTE_SECONDAIRE = "#666666"


# ----------------------------------------------------------------------
# Outils : Docker
# ----------------------------------------------------------------------
def docker(*arguments):
    """Lance une commande docker et renvoie sa sortie texte."""
    commande = COMMANDE_DOCKER + list(arguments)
    resultat = subprocess.run(commande, capture_output=True, text=True)
    if resultat.returncode != 0:
        raise RuntimeError(f"Échec de {' '.join(commande)} : {resultat.stderr.strip()}")
    return resultat.stdout


def arreter_noeuds(noeuds):
    if noeuds:
        print(f"    -> panne de {', '.join(noeuds)}")
        docker("stop", *noeuds)


def demarrer_noeuds(noeuds):
    if noeuds:
        docker("start", *noeuds)
        attendre_noeuds_vivants(noeuds)


def vider_noeud(noeud):
    """Simule un disque neuf : supprime tous les morceaux du nœud."""
    docker("exec", noeud, "sh", "-c", "rm -f /data/*")


def morceaux_du_noeud(noeud):
    return docker("exec", noeud, "ls", "/data").split()


def empreinte_morceau(noeud, nom_morceau):
    """SHA-256 d'un morceau, calculé directement dans le conteneur."""
    sortie = docker("exec", noeud, "sha256sum", f"/data/{nom_morceau}")
    return sortie.split()[0]


# ----------------------------------------------------------------------
# Outils : API du central
# ----------------------------------------------------------------------
def etat_noeuds():
    """{nom du nœud: "vivant" ou "mort"}."""
    noeuds = requests.get(f"{URL_CENTRAL}/etat", timeout=10).json()["noeuds"]
    return {n["nom"]: "vivant" if n["vivant"] else "mort" for n in noeuds}


def attendre_noeuds_vivants(noeuds, delai_max=30):
    """Attend que le central voie tous ces nœuds comme vivants."""
    fin = time.time() + delai_max
    while time.time() < fin:
        try:
            etats = etat_noeuds()
            if all(etats[n] == "vivant" for n in noeuds):
                return
        except requests.RequestException:
            pass                 # le central lui-même n'est peut-être pas prêt
        time.sleep(0.5)
    raise RuntimeError(f"Les nœuds {noeuds} ne sont pas revenus après {delai_max} s")


def ecrire_fichier(nom, contenu):
    """Envoie le fichier en RS et renvoie son identifiant."""
    reponse = requests.post(f"{URL_CENTRAL}/fichier", params={"algo": "rs", "nom": nom},
                            data=contenu, timeout=30)
    reponse.raise_for_status()
    return reponse.json()["id"]


def lire_fichier(id_fichier):
    """Renvoie (réponse JSON du central, contenu restitué, durée en secondes)."""
    debut = time.perf_counter()
    resultat = requests.get(f"{URL_CENTRAL}/fichier/{id_fichier}", timeout=30).json()
    contenu = b""
    if "fichier" in resultat.get("liens", {}):
        contenu = requests.get(URL_CENTRAL + resultat["liens"]["fichier"], timeout=30).content
    return resultat, contenu, time.perf_counter() - debut


def reparer():
    """Appelle /reparer et renvoie (rapport JSON, durée en secondes)."""
    debut = time.perf_counter()
    reponse = requests.post(f"{URL_CENTRAL}/reparer", timeout=60)
    duree = time.perf_counter() - debut
    reponse.raise_for_status()
    return reponse.json(), duree


def sha256(octets):
    return hashlib.sha256(octets).hexdigest()


def verifier(condition, message):
    """Petit assert qui explique ce qui a échoué."""
    if not condition:
        raise AssertionError(message)
    print(f"    OK : {message}")


def lecture_identique(id_fichier, contenu_attendu):
    resultat, contenu, duree = lire_fichier(id_fichier)
    verifier(resultat["statut"] == "intact", f"lecture intacte ({duree:.2f} s)")
    verifier(sha256(contenu) == sha256(contenu_attendu), "SHA-256 identique à l'original")


# ----------------------------------------------------------------------
# Les tests
# ----------------------------------------------------------------------
# Un fichier de taille non multiple de 6 : le padding est donc testé.
CONTENU_TEST = os.urandom(60_001)
NOM_TEST = "fichier_test.bin"
ID_TEST = None                        # donné par le central à l'écriture (test 1)


def test_1_ecriture_lecture():
    global ID_TEST
    ID_TEST = ecrire_fichier(NOM_TEST, CONTENU_TEST)
    print(f"    fichier de {len(CONTENU_TEST)} octets écrit (id {ID_TEST})")
    lecture_identique(ID_TEST, CONTENU_TEST)


def test_2_pannes_tolerees():
    for pannes in (["noeud1"], ["noeud1", "noeud3", "noeud5", "noeud8"]):
        arreter_noeuds(pannes)
        try:
            lecture_identique(ID_TEST, CONTENU_TEST)
        finally:
            demarrer_noeuds(pannes)


def test_3_trop_de_pannes():
    """5 pannes > m = 4 : mode dégradé, D3, D5 et D6 survivent (la moitié du fichier)."""
    pannes = ["noeud1", "noeud2", "noeud4", "noeud7", "noeud9"]
    arreter_noeuds(pannes)
    try:
        resultat, contenu, _ = lire_fichier(ID_TEST)
        verifier(resultat["statut"] == "degrade", "le central passe en mode dégradé sans planter")
        verifier(resultat["morceaux_perdus"] == ["D1", "D2", "D4"], "D1, D2 et D4 sont annoncés perdus")
        taille = len(CONTENU_TEST)
        survivants = [(debut, min(fin, taille)) for debut, fin in
                      ((2 * 10_001, 3 * 10_001), (4 * 10_001, 6 * 10_001))]
        verifier(all(contenu[a:b] == CONTENU_TEST[a:b] for a, b in survivants),
                 "les octets de D3, D5 et D6 sont exacts")
    finally:
        demarrer_noeuds(pannes)


def test_4_reparation():
    noeud = "noeud3"
    morceau = f"{ID_TEST}.morceau2"           # noeud3 porte le morceau d'index 2
    empreinte_avant = empreinte_morceau(noeud, morceau)

    vider_noeud(noeud)
    verifier(morceau not in morceaux_du_noeud(noeud), f"{noeud} a perdu son morceau")

    rapport, duree = reparer()
    verifier(noeud in rapport["fichiers"][ID_TEST]["repares"],
             f"/reparer a reconstruit le morceau sur {noeud} ({duree:.2f} s)")
    verifier(morceau in morceaux_du_noeud(noeud), "le morceau est de retour sur le disque")
    verifier(empreinte_morceau(noeud, morceau) == empreinte_avant,
             "le morceau reconstruit est identique à l'original")
    lecture_identique(ID_TEST, CONTENU_TEST)


def un_essai_aleatoire(numero, resultats):
    """
    Un essai : nb_pannes nœuds tombent (docker stop), on lit le fichier.
    Si la panne est récupérable (<= M), les nœuds reviennent avec un
    disque vide et on mesure le temps de /reparer. Au-delà de M, on
    considère une panne temporaire : les nœuds reviennent intacts, sinon
    le fichier serait perdu pour tous les essais suivants.
    """
    nb_pannes = random.randint(0, PANNES_MAX_ALEATOIRES)
    pannes = random.sample(NOEUDS, nb_pannes)
    arreter_noeuds(pannes)
    try:
        resultat, contenu, duree_lecture = lire_fichier(ID_TEST)
    finally:
        demarrer_noeuds(pannes)

    reussi = resultat["statut"] == "intact" and sha256(contenu) == sha256(CONTENU_TEST)
    attendu = nb_pannes <= M
    print(f"    essai {numero:2d} : {nb_pannes} panne(s) -> "
          f"{'lecture OK' if reussi else 'échec'} en {duree_lecture:.2f} s")
    if reussi != attendu:
        raise AssertionError(f"essai {numero} : résultat inattendu avec {nb_pannes} pannes")

    resultats["lecture"].append((nb_pannes, reussi, duree_lecture))
    if 0 < nb_pannes <= M:
        for noeud in pannes:
            vider_noeud(noeud)
        rapport, duree_reparation = reparer()
        # On ne compte que notre fichier : d'autres fichiers peuvent exister.
        nb_repares = len(rapport["fichiers"][ID_TEST]["repares"])
        if nb_repares != nb_pannes:
            raise AssertionError(f"essai {numero} : {nb_repares} morceaux réparés "
                                 f"au lieu de {nb_pannes}")
        resultats["reparation"].append((nb_pannes, duree_reparation))


def test_5_pannes_aleatoires():
    random.seed(2026)                  # résultats reproductibles
    resultats = {"lecture": [], "reparation": []}
    for numero in range(1, NB_ESSAIS + 1):
        un_essai_aleatoire(numero, resultats)

    lectures = resultats["lecture"]
    nb_reussis = sum(1 for _, reussi, _ in lectures if reussi)
    print(f"    taux de réussite global : {nb_reussis}/{len(lectures)}")
    afficher_tableau(resultats)
    tracer_graphiques(resultats)


# ----------------------------------------------------------------------
# Statistiques et graphiques
# ----------------------------------------------------------------------
def regrouper(couples):
    """[(cle, valeur), ...] -> {cle: [valeurs]} trié par clé."""
    groupes = defaultdict(list)
    for cle, valeur in couples:
        groupes[cle].append(valeur)
    return dict(sorted(groupes.items()))


def moyenne(valeurs):
    return sum(valeurs) / len(valeurs)


def afficher_tableau(resultats):
    reussites = regrouper((n, r) for n, r, _ in resultats["lecture"])
    durees = regrouper((n, d) for n, _, d in resultats["lecture"])
    reparations = regrouper(resultats["reparation"])
    print("\n    pannes | essais | réussite | lecture moy. | réparation moy.")
    for n in reussites:
        taux = 100 * moyenne(reussites[n])
        reparation = f"{moyenne(reparations[n]):.2f} s" if n in reparations else "-"
        print(f"    {n:6d} | {len(reussites[n]):6d} | {taux:7.0f}% "
              f"| {moyenne(durees[n]):10.2f} s | {reparation:>15}")


def preparer_axes(axe, titre, etiquette_y):
    axe.set_title(titre, color=TEXTE, loc="left", fontsize=12)
    axe.set_xlabel("Nombre de nœuds en panne", color=TEXTE_SECONDAIRE)
    axe.set_ylabel(etiquette_y, color=TEXTE_SECONDAIRE)
    axe.spines[["top", "right"]].set_visible(False)
    axe.spines[["left", "bottom"]].set_color("#cccccc")
    axe.tick_params(colors=TEXTE_SECONDAIRE)
    axe.grid(axis="y", color="#e6e6e6", linewidth=0.8)
    axe.set_axisbelow(True)


def marquer_zone_irrecuperable(axe):
    """Grise la zone où il y a plus de M pannes."""
    axe.axvspan(M + 0.5, PANNES_MAX_ALEATOIRES + 0.5, color=GRIS_ZONE, zorder=0)
    axe.text(M + 0.6, axe.get_ylim()[1] * 0.95, f"> m = {M} pannes :\nirrécupérable",
             color=TEXTE_SECONDAIRE, fontsize=9, va="top")


def tracer_taux_reussite(resultats, chemin):
    reussites = regrouper((n, r) for n, r, _ in resultats["lecture"])
    pannes = list(reussites)
    taux = [100 * moyenne(reussites[n]) for n in pannes]

    figure, axe = plt.subplots(figsize=(8, 4.5))
    barres = axe.bar(pannes, taux, color=BLEU, width=0.6)
    for barre, n, t in zip(barres, pannes, taux):
        axe.text(barre.get_x() + barre.get_width() / 2, barre.get_height() + 2,
                 f"{t:.0f} %\n({len(reussites[n])} essais)",
                 ha="center", va="bottom", fontsize=8, color=TEXTE)
    preparer_axes(axe, f"Taux de réussite de lecture (k = {K}, m = {M}, "
                       f"{NB_ESSAIS} essais)", "Lectures réussies (%)")
    axe.set_ylim(0, 125)
    axe.set_xlim(-0.5, PANNES_MAX_ALEATOIRES + 0.5)
    axe.set_xticks(range(PANNES_MAX_ALEATOIRES + 1))
    marquer_zone_irrecuperable(axe)
    figure.tight_layout()
    figure.savefig(chemin, dpi=120)
    plt.close(figure)


def tracer_points_et_moyenne(axe, couples):
    """Chaque mesure en point léger, la moyenne en barre."""
    groupes = regrouper(couples)
    axe.bar(list(groupes), [moyenne(v) for v in groupes.values()],
            color=BLEU, width=0.6, alpha=0.35, label="moyenne")
    x = [n for n, _ in couples]
    y = [d for _, d in couples]
    axe.scatter(x, y, color=BLEU, s=18, zorder=3, label="un essai")
    axe.legend(frameon=False, fontsize=9, labelcolor=TEXTE)


def tracer_temps(resultats, chemin):
    figure, (axe_lecture, axe_reparation) = plt.subplots(1, 2, figsize=(11, 4.5))

    lectures = [(n, d) for n, _, d in resultats["lecture"]]
    tracer_points_et_moyenne(axe_lecture, lectures)
    preparer_axes(axe_lecture, "Temps de lecture (GET /fichier)", "Durée (s)")
    axe_lecture.set_xlim(-0.5, PANNES_MAX_ALEATOIRES + 0.5)
    axe_lecture.set_xticks(range(PANNES_MAX_ALEATOIRES + 1))
    marquer_zone_irrecuperable(axe_lecture)

    tracer_points_et_moyenne(axe_reparation, resultats["reparation"])
    preparer_axes(axe_reparation, "Temps de réparation (POST /reparer)", "Durée (s)")
    axe_reparation.set_xlabel("Nombre de nœuds vidés à reconstruire", color=TEXTE_SECONDAIRE)
    axe_reparation.set_xticks(range(1, M + 1))

    figure.tight_layout()
    figure.savefig(chemin, dpi=120)
    plt.close(figure)


def tracer_graphiques(resultats):
    tracer_taux_reussite(resultats, "resultats_taux_reussite.png")
    tracer_temps(resultats, "resultats_temps.png")
    print("    graphiques enregistrés : resultats_taux_reussite.png, resultats_temps.png")


# ----------------------------------------------------------------------
# Programme principal
# ----------------------------------------------------------------------
TESTS = [
    ("Test 1 : écriture puis relecture", test_1_ecriture_lecture),
    ("Test 2 : 1 puis 4 pannes tolérées", test_2_pannes_tolerees),
    ("Test 3 : 5 pannes -> mode dégradé", test_3_trop_de_pannes),
    ("Test 4 : nœud vidé puis réparé", test_4_reparation),
    (f"Test 5 : {NB_ESSAIS} essais avec pannes aléatoires", test_5_pannes_aleatoires),
]


def lancer_un_test(titre, fonction):
    print(f"\n=== {titre}")
    debut = time.perf_counter()
    try:
        fonction()
        statut = "RÉUSSI"
    except Exception as erreur:            # on veut continuer avec les tests suivants
        print(f"    ÉCHEC : {erreur}")
        statut = "ÉCHOUÉ"
    return titre, statut, time.perf_counter() - debut


def main():
    print("Attente du central et des 10 nœuds...")
    attendre_noeuds_vivants(NOEUDS)

    bilan = []
    try:
        for titre, fonction in TESTS:
            bilan.append(lancer_un_test(titre, fonction))
    finally:
        print("\nRedémarrage de tous les nœuds (nettoyage)...")
        docker("start", *NOEUDS)

    print("\n================ BILAN ================")
    for titre, statut, duree in bilan:
        print(f"  [{statut}] {titre} ({duree:.1f} s)")
    nb_echecs = sum(1 for _, statut, _ in bilan if statut != "RÉUSSI")
    print(f"  {len(bilan) - nb_echecs}/{len(bilan)} tests réussis")
    return 1 if nb_echecs else 0


if __name__ == "__main__":
    sys.exit(main())
