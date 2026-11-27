"""
Scénarios de démonstration du prototype de stockage Reed-Solomon.

Lancer avec :  python simulation.py
"""

import hashlib
import random

from central import Central, ErreurLecture

K = 4
M = 2
NB_ESSAIS_MONTE_CARLO = 1000
FICHIER_GRAPHIQUE = "taux_reussite.png"

TEXTE_EXEMPLE = (
    "Le codage de Reed-Solomon permet de stocker un fichier sur plusieurs "
    "noeuds de façon à pouvoir le relire même si certains noeuds tombent en "
    "panne. Avec k morceaux de données et m morceaux de parité, on tolère "
    "jusqu'à m pannes simultanées, pour un surcoût de stockage de m/k "
    "seulement (au lieu de 200 % pour une triple réplication)."
)


def empreinte(contenu):
    """SHA-256 : si deux empreintes sont égales, les contenus sont identiques."""
    return hashlib.sha256(contenu).hexdigest()


def titre(texte):
    print()
    print("=" * 70)
    print(texte)
    print("=" * 70)


def verifier_lecture(central, nom, empreinte_attendue):
    contenu_relu = central.lire_fichier(nom)
    empreinte_relue = empreinte(contenu_relu)
    identique = empreinte_relue == empreinte_attendue
    print(f"  SHA-256 relu : {empreinte_relue[:16]}... -> "
          f"{'IDENTIQUE' if identique else 'DIFFÉRENT !'}")
    return identique


def faire_tomber(central, id_noeud):
    print(f"[Central] Nœud {id_noeud} en panne !")
    central.noeuds[id_noeud].tomber_en_panne()


# ----------------------------------------------------------------------
# Scénario 1 : pannes tolérées (1 puis 2 nœuds)
# ----------------------------------------------------------------------
def scenario_pannes_tolerees(generateur):
    titre(f"Scénario 1 : écriture puis pannes tolérées (k={K}, m={M})")
    central = Central(K, M)
    contenu = TEXTE_EXEMPLE.encode("utf-8")
    empreinte_origine = empreinte(contenu)
    print(f"  SHA-256 d'origine : {empreinte_origine[:16]}...")

    central.ecrire_fichier("rapport.txt", contenu)
    morceaux_avant_pannes = {noeud.id: noeud.lire("rapport.txt") for noeud in central.noeuds}

    # On choisit 2 nœuds distincts au hasard, qui tombent l'un après l'autre.
    victimes = generateur.sample(range(central.n), 2)

    faire_tomber(central, victimes[0])
    assert verifier_lecture(central, "rapport.txt", empreinte_origine)

    faire_tomber(central, victimes[1])
    assert verifier_lecture(central, "rapport.txt", empreinte_origine)

    # Réparation : chaque nœud doit retrouver EXACTEMENT son ancien morceau.
    for id_noeud in victimes:
        central.reparer_noeud(id_noeud)
        morceau_reconstruit = central.noeuds[id_noeud].lire("rapport.txt")
        assert morceau_reconstruit == morceaux_avant_pannes[id_noeud]
    print("  Morceaux reconstruits identiques aux originaux : OK")
    assert verifier_lecture(central, "rapport.txt", empreinte_origine)


# ----------------------------------------------------------------------
# Scénario 2 : m + 1 pannes, la lecture doit échouer proprement
# ----------------------------------------------------------------------
def scenario_trop_de_pannes(generateur):
    titre(f"Scénario 2 : {M + 1} pannes (au-delà de la tolérance m={M})")
    central = Central(K, M)
    central.ecrire_fichier("rapport.txt", TEXTE_EXEMPLE)

    for id_noeud in sorted(generateur.sample(range(central.n), M + 1)):
        faire_tomber(central, id_noeud)

    try:
        central.lire_fichier("rapport.txt")
        print("  ERREUR : la lecture aurait dû échouer !")
    except ErreurLecture as erreur:
        print(f"  Échec propre, exception attrapée : ErreurLecture({erreur})")


# ----------------------------------------------------------------------
# Scénario 3 : mise à jour avec la formule delta
# ----------------------------------------------------------------------
def scenario_mise_a_jour(generateur):
    titre("Scénario 3 : mise à jour d'un morceau avec la formule delta")
    central = Central(K, M)
    central.ecrire_fichier("rapport.txt", TEXTE_EXEMPLE)
    taille_morceau = central.fichiers["rapport.txt"]["taille_morceau"]

    # On remplace le morceau de données n°1 par un texte de même taille.
    index = 1
    nouveau_morceau = "MODIFIÉ ! ".encode("utf-8") * taille_morceau
    nouveau_morceau = nouveau_morceau[:taille_morceau]
    central.mettre_a_jour("rapport.txt", index, nouveau_morceau)

    # Contenu attendu = ancien texte dont le morceau 1 a été remplacé.
    ancien = TEXTE_EXEMPLE.encode("utf-8")
    debut, fin = index * taille_morceau, (index + 1) * taille_morceau
    attendu = (ancien[:debut] + nouveau_morceau + ancien[fin:])[: len(ancien)]

    # Vérification 1 : les parités mises à jour par delta sont les mêmes
    # que celles d'un réencodage complet.
    donnees = [central.noeuds[i].lire("rapport.txt") for i in range(K)]
    parites_reencodees = central.codeur.encoder(donnees)[K:]
    parites_delta = [central.noeuds[K + i].lire("rapport.txt") for i in range(M)]
    assert parites_delta == parites_reencodees
    print("  Parités delta == parités d'un réencodage complet : OK")

    # Vérification 2 : on fait tomber 2 nœuds dont le nœud modifié.
    autre = generateur.choice([i for i in range(central.n) if i != index])
    faire_tomber(central, index)
    faire_tomber(central, autre)
    assert verifier_lecture(central, "rapport.txt", empreinte(attendu))


# ----------------------------------------------------------------------
# Scénario 4 : Monte Carlo
# ----------------------------------------------------------------------
def scenario_monte_carlo(generateur):
    titre(f"Scénario 4 : Monte Carlo ({NB_ESSAIS_MONTE_CARLO} essais, pannes aléatoires)")
    n = K + M
    essais_par_pannes = [0] * (n + 1)
    reussites_par_pannes = [0] * (n + 1)

    for _ in range(NB_ESSAIS_MONTE_CARLO):
        # Chaque essai part d'un système neuf avec un contenu aléatoire,
        # pour que les essais soient indépendants.
        central = Central(K, M, verbeux=False)
        taille = generateur.randint(1, 200)
        contenu = bytes(generateur.randrange(256) for _ in range(taille))
        central.ecrire_fichier("aleatoire.bin", contenu)

        nb_pannes = generateur.randint(0, n)
        for id_noeud in generateur.sample(range(n), nb_pannes):
            central.noeuds[id_noeud].tomber_en_panne()

        essais_par_pannes[nb_pannes] += 1
        try:
            if empreinte(central.lire_fichier("aleatoire.bin")) == empreinte(contenu):
                reussites_par_pannes[nb_pannes] += 1
        except ErreurLecture:
            pass  # échec attendu au-delà de m pannes

    taux = []
    print(f"  {'Pannes':>6} | {'Essais':>6} | {'Réussites':>9} | {'Taux':>7}")
    print("  " + "-" * 39)
    for nb_pannes in range(n + 1):
        essais = essais_par_pannes[nb_pannes]
        pourcentage = 100.0 * reussites_par_pannes[nb_pannes] / essais if essais else 0.0
        taux.append(pourcentage)
        print(f"  {nb_pannes:>6} | {essais:>6} | {reussites_par_pannes[nb_pannes]:>9} | "
              f"{pourcentage:>6.1f}%")

    tracer_graphique(taux, essais_par_pannes)


def tracer_graphique(taux, essais_par_pannes):
    # Import ici : le reste du programme fonctionne même sans matplotlib.
    import matplotlib
    matplotlib.use("Agg")  # pas de fenêtre : on enregistre une image
    import matplotlib.pyplot as plt

    bleu, texte, texte_secondaire = "#257de0", "#191919", "#666666"
    grille, axe = "#e7e7e7", "#c2c2c2"

    nb_pannes = list(range(len(taux)))
    figure, repere = plt.subplots(figsize=(7.5, 4.5))
    barres = repere.bar(nb_pannes, taux, width=0.6, color=bleu, zorder=3)

    # Étiquette de valeur au-dessus de chaque barre (7 barres seulement).
    for barre, valeur, essais in zip(barres, taux, essais_par_pannes):
        repere.annotate(f"{valeur:.0f} %\n({essais} essais)",
                        (barre.get_x() + barre.get_width() / 2, valeur),
                        xytext=(0, 4), textcoords="offset points",
                        ha="center", va="bottom", fontsize=8, color=texte)

    # Frontière théorique : au-delà de m pannes, les données sont perdues.
    repere.axvline(M + 0.5, color=texte_secondaire, linestyle="--", linewidth=1)
    repere.text(M + 0.6, 50, f"limite de tolérance\nm = {M} pannes",
                color=texte_secondaire, fontsize=9, va="center")

    repere.set_title(f"Taux de réussite de lecture selon le nombre de pannes "
                     f"(RS k={K}, m={M})", color=texte, fontsize=11, loc="left")
    repere.set_xlabel("Nombre de nœuds en panne", color=texte_secondaire)
    repere.set_ylabel("Lectures réussies (%)", color=texte_secondaire)
    repere.set_xticks(nb_pannes)
    repere.set_ylim(0, 118)
    repere.set_yticks(range(0, 101, 25))
    repere.tick_params(colors=texte_secondaire, length=0)
    repere.grid(axis="y", color=grille, linewidth=0.8, zorder=0)
    for cote in ("top", "right", "left"):
        repere.spines[cote].set_visible(False)
    repere.spines["bottom"].set_color(axe)

    figure.tight_layout()
    figure.savefig(FICHIER_GRAPHIQUE, dpi=150)
    plt.close(figure)
    print(f"  Graphique enregistré dans {FICHIER_GRAPHIQUE}")


def main():
    # Graine fixe : la simulation est reproductible d'une exécution à l'autre.
    generateur = random.Random(2026)
    scenario_pannes_tolerees(generateur)
    scenario_trop_de_pannes(generateur)
    scenario_mise_a_jour(generateur)
    scenario_monte_carlo(generateur)
    print()
    print("Simulation terminée.")


if __name__ == "__main__":
    main()
