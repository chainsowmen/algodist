"""
Métriques des opérations du central, enregistrées dans metriques.json.

Une entrée par opération (écriture, lecture ou réparation d'un fichier) :
    {"horodatage": "2026-11-28 14:03:12", "operation": "lecture",
     "algo": "lrc", "fichier": "photo.png", "taille": 52341,
     "temps_encodage_ms": None, "temps_decodage_ms": 812.4,
     "morceaux_lus": 9, "octets_transferes": 52344, "nb_pannes": 5,
     "morceaux_repares": None, "statut": "degrade",
     "pourcentage_recupere": 66.7, "succes": False}

statut : "intact", "degrade" ou "perdu" pour une lecture ; "complet" ou
"incomplet" pour une écriture. succes = lecture intacte / écriture relisible.

Ce module n'utilise pas Flask : on peut tester resumer() sans lancer le
central (voir tests/test_metriques.py).
"""

import json
import os
import threading
import time

FICHIER_METRIQUES = os.environ.get("FICHIER_METRIQUES", "/meta/metriques.json")
OPERATIONS = ("ecriture", "lecture", "reparation")
CHAMPS_NUMERIQUES = ("taille", "temps_encodage_ms", "temps_decodage_ms",
                     "morceaux_lus", "octets_transferes", "nb_pannes", "morceaux_repares",
                     "pourcentage_recupere")
CHAMPS_TEXTE = ("statut",)

_verrou = threading.Lock()     # Flask traite plusieurs requêtes en parallèle


# ----------------------------------------------------------------------
# Lecture / écriture du fichier
# ----------------------------------------------------------------------
def charger(chemin=None):
    chemin = chemin or FICHIER_METRIQUES
    if not os.path.exists(chemin):
        return []
    with open(chemin, "r", encoding="utf-8") as fichier:
        return json.load(fichier)


def enregistrer(operation, algo, fichier, succes, chemin=None, **mesures):
    """Ajoute une entrée. Les mesures absentes valent None (ex. pas d'encodage en lecture)."""
    if operation not in OPERATIONS:
        raise ValueError(f"Opération inconnue : {operation}")
    entree = {"horodatage": time.strftime("%Y-%m-%d %H:%M:%S"),
              "operation": operation, "algo": algo, "fichier": fichier, "succes": succes}
    for champ in CHAMPS_NUMERIQUES + CHAMPS_TEXTE:
        entree[champ] = mesures.get(champ)

    chemin = chemin or FICHIER_METRIQUES
    with _verrou:
        entrees = charger(chemin)
        entrees.append(entree)
        os.makedirs(os.path.dirname(chemin) or ".", exist_ok=True)
        with open(chemin, "w", encoding="utf-8") as sortie:
            json.dump(entrees, sortie, indent=1, ensure_ascii=False)
    return entree


def effacer(chemin=None):
    chemin = chemin or FICHIER_METRIQUES
    with _verrou:
        if os.path.exists(chemin):
            os.remove(chemin)


# ----------------------------------------------------------------------
# Résumé par algorithme
# ----------------------------------------------------------------------
def moyenne(valeurs):
    """Moyenne des valeurs connues (None ignorés), ou None s'il n'y en a aucune."""
    connues = [v for v in valeurs if v is not None]
    return sum(connues) / len(connues) if connues else None


def resumer_operation(entrees):
    """Nombre, taux de succès et moyenne de chaque mesure pour une liste d'entrées."""
    resume = {"nb": len(entrees),
              "taux_succes": moyenne([1 if e["succes"] else 0 for e in entrees])}
    for champ in CHAMPS_NUMERIQUES:
        resume[f"{champ}_moyen"] = moyenne([e.get(champ) for e in entrees])
    return resume


def survie_par_nb_pannes(lectures):
    """{nb de pannes: {"essais": .., "succes": .., "taux": ..}} pour les lectures."""
    par_pannes = {}
    for entree in lectures:
        case = par_pannes.setdefault(entree["nb_pannes"] or 0, {"essais": 0, "succes": 0})
        case["essais"] += 1
        case["succes"] += 1 if entree["succes"] else 0
    for case in par_pannes.values():
        case["taux"] = case["succes"] / case["essais"]
    return dict(sorted(par_pannes.items()))


def pourcentage_par_nb_pannes(lectures):
    """{nb de pannes: pourcentage moyen récupéré} (intact = 100, perdu = 0)."""
    par_pannes = {}
    for entree in lectures:
        if entree.get("pourcentage_recupere") is not None:
            par_pannes.setdefault(entree["nb_pannes"] or 0, []).append(entree["pourcentage_recupere"])
    return {pannes: moyenne(valeurs) for pannes, valeurs in sorted(par_pannes.items())}


def resumer(entrees, algorithmes):
    """
    Résumé affiché par la page « Comparaison ».

    La mesure la plus parlante pour LRC est "lectures pour réparer 1
    panne" : on ne garde que les réparations d'un seul morceau, sinon on
    mélangerait des cas qui n'ont rien à voir.
    """
    resume = {}
    for algo in algorithmes:
        a_moi = [e for e in entrees if e["algo"] == algo]
        par_operation = {op: [e for e in a_moi if e["operation"] == op] for op in OPERATIONS}
        reparations_1_panne = [e for e in par_operation["reparation"]
                               if e["succes"] and e.get("morceaux_repares") == 1]
        degradees = [e for e in par_operation["lecture"] if e.get("statut") == "degrade"]
        resume[algo] = {
            "nb_operations": len(a_moi),
            **{op: resumer_operation(liste) for op, liste in par_operation.items()},
            "lectures_reparation_1_panne": moyenne([e["morceaux_lus"] for e in reparations_1_panne]),
            "octets_reparation_1_panne": moyenne([e["octets_transferes"] for e in reparations_1_panne]),
            "survie_par_nb_pannes": survie_par_nb_pannes(par_operation["lecture"]),
            # Quand on ne peut pas tout relire, combien récupère-t-on quand même ?
            "nb_lectures_degradees": len(degradees),
            "pourcentage_moyen_degrade": moyenne([e["pourcentage_recupere"] for e in degradees]),
            "pourcentage_moyen_par_nb_pannes": pourcentage_par_nb_pannes(par_operation["lecture"]),
        }
    return resume
