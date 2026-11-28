"""
Nœud central (coordinateur) de la simulation distribuée.

Le central ne garde aucun morceau : il découpe et encode les fichiers
avec Reed-Solomon RS(6, 4) OU avec LRC(6, 2, 2) (au choix, fichier par
fichier), puis envoie le morceau numéro i au nœud numéro i+1
(noeud1 .. noeud10) par HTTP.

                  noeud1..6   noeud7  noeud8  noeud9  noeud10
    RS(6, 4)   :  D1..D6      P1      P2      P3      P4      (4 parités globales)
    LRC(6,2,2) :  D1..D6      P1      P2      Q1      Q2      (P = locales, Q = globales)

Il mémorise les métadonnées de chaque fichier (algorithme, taille
d'origine, taille d'un morceau, type, SHA-256) dans
/meta/metadonnees.json, et une mesure par opération dans
/meta/metriques.json (voir metriques.py).

Lecture économe : le central demande d'abord quels nœuds sont vivants
(/sante, requête légère), puis ne télécharge QUE les morceaux du plan
de lecture du code (codage.plan_lecture). C'est ce qui rend les mesures
"morceaux lus" et "octets transférés" honnêtes : sans cela, LRC ne
pourrait pas montrer son avantage en réparation.

API (port 8000) :
    POST   /fichier/<nom>?algo=rs|lrc   écrit un fichier (corps = contenu)
    GET    /fichier/<nom>               relit un fichier avec son algorithme
    GET    /fichiers                    liste des fichiers stockés
    GET    /etat                        quels nœuds sont vivants
    POST   /reparer                     recrée les morceaux perdus sur les nœuds vivants
    GET    /metriques                   résumé des mesures par algorithme
    DELETE /metriques                   remet les mesures à zéro

Interface web (http://localhost:8000/) :
    GET  /                       la page HTML
    GET  /comparaison            la page de comparaison RS / LRC
    GET  /noeuds                 état détaillé des 10 nœuds
    POST /noeuds/<nom>/panne     docker stop  <nom>
    POST /noeuds/<nom>/demarrer  docker start <nom>
    POST /noeuds/<nom>/vider     efface le disque du nœud
    GET  /journal?apres=<n>      requêtes envoyées aux nœuds (en direct)
"""

import hashlib
import json
import mimetypes
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests
from flask import Flask, jsonify, request, send_file

import journal_requetes
import metriques
import pilote_docker
from codage import ALGORITHMES, ErreurDecodage, fabrique_codage, proprietes_theoriques

# ----------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------
CODAGES = {nom: fabrique_codage(nom) for nom in ALGORITHMES}
ALGO_PAR_DEFAUT = "rs"     # les fichiers écrits avant l'arrivée de LRC étaient en RS
K = 6                      # morceaux de données (les mêmes pour les deux codes)
N = 10                     # nombre total de nœuds
assert all(c.k == K and c.n == N for c in CODAGES.values()), "un morceau par nœud"

NOEUDS = [f"noeud{i}" for i in range(1, N + 1)]
PORT_NOEUD = 5000
DELAI_MAX = 1.0            # secondes avant de considérer un nœud comme mort
TAILLE_MAX_FICHIER = 5 * 1024 * 1024   # codage en Python pur : ~2 s par Mo
FICHIER_META = os.environ.get("FICHIER_META", "/meta/metadonnees.json")
DOSSIER = os.path.dirname(os.path.abspath(__file__))
PAGE_INTERFACE = os.path.join(DOSSIER, "interface.html")
PAGE_COMPARAISON = os.path.join(DOSSIER, "comparaison.html")

FORMAT_NOM_VALIDE = re.compile(r"^[A-Za-z0-9._-]+$")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = TAILLE_MAX_FICHIER
verrou_meta = threading.Lock()   # Flask traite les requêtes en parallèle
_cache_theorique = {}            # propriétés exactes des codes, calculées une fois


def journal(message):
    print(f"[Central] {message}", flush=True)


def reponse_erreur(message, code):
    journal(f"ERREUR {code} : {message}")
    return jsonify({"erreur": message}), code


def millisecondes_depuis(debut):
    return round((time.perf_counter() - debut) * 1000, 2)


def role_du_noeud(index):
    """Ce que porte le nœud : 'donnée D1' ou 'RS : P1 · LRC : Q1'."""
    if index < K:
        return f"donnée D{index + 1}"
    noms = [f"{nom.upper()} : {codage.nom_morceau(index)}" for nom, codage in CODAGES.items()]
    return " · ".join(noms)


# ----------------------------------------------------------------------
# Métadonnées (algorithme et taille d'origine de chaque fichier, etc.)
# ----------------------------------------------------------------------
def charger_metadonnees():
    if not os.path.exists(FICHIER_META):
        return {}
    with open(FICHIER_META, "r", encoding="utf-8") as fichier:
        return json.load(fichier)


def enregistrer_metadonnees_fichier(nom, infos):
    with verrou_meta:
        metadonnees = charger_metadonnees()
        metadonnees[nom] = infos
        os.makedirs(os.path.dirname(FICHIER_META), exist_ok=True)
        with open(FICHIER_META, "w", encoding="utf-8") as fichier:
            json.dump(metadonnees, fichier, indent=2)


def algo_du_fichier(infos):
    return infos.get("algo", ALGO_PAR_DEFAUT)


def deviner_type(nom, type_recu):
    """Type MIME du fichier (pour l'afficher correctement à la relecture)."""
    if type_recu and type_recu != "application/x-www-form-urlencoded":
        return type_recu
    return mimetypes.guess_type(nom)[0] or "application/octet-stream"


# ----------------------------------------------------------------------
# Découpage (le padding est retiré à la lecture grâce à la taille d'origine)
# ----------------------------------------------------------------------
def decouper(contenu):
    """Coupe le contenu en K morceaux de même taille, complétés par des zéros."""
    taille_morceau = max(1, -(-len(contenu) // K))   # division arrondie au-dessus
    contenu_complete = contenu + bytes(taille_morceau * K - len(contenu))
    morceaux = [contenu_complete[i * taille_morceau:(i + 1) * taille_morceau]
                for i in range(K)]
    return morceaux, taille_morceau


def nom_morceau(nom_fichier, index):
    """Nom sous lequel le morceau numéro index est rangé sur son nœud."""
    return f"{nom_fichier}.morceau{index}"


# ----------------------------------------------------------------------
# Communication avec les nœuds
# ----------------------------------------------------------------------
def url_noeud(noeud, chemin):
    return f"http://{noeud}:{PORT_NOEUD}{chemin}"


def en_parallele(fonction, elements):
    """
    Applique fonction à chaque élément en même temps (un thread par nœud).
    Ainsi, 4 nœuds morts coûtent ~1 s au total et pas 4 x 1 s.
    """
    elements = list(elements)
    if not elements:
        return []
    with ThreadPoolExecutor(max_workers=N) as executeur:
        return list(executeur.map(fonction, elements))


def requete_noeud(operation, methode, noeud, chemin, donnees=None):
    """
    Envoie une requête HTTP à un nœud et l'inscrit dans le journal de
    l'opération. Renvoie la réponse, ou None si le nœud ne répond pas.
    """
    debut = time.perf_counter()
    try:
        reponse = requests.request(methode, url_noeud(noeud, chemin),
                                   data=donnees, timeout=DELAI_MAX)
    except requests.RequestException:
        reponse = None
    duree = time.perf_counter() - debut

    if reponse is None:
        resultat, octets = "ne répond pas", 0
    elif methode == "PUT":
        resultat, octets = reponse.status_code, len(donnees)
    else:
        resultat = reponse.status_code
        octets = len(reponse.content) if reponse.status_code == 200 else 0
    journal_requetes.ajouter_requete(operation, methode, noeud, chemin,
                                     resultat, octets, duree)
    return reponse


def noeud_est_vivant(noeud):
    """Ping sans journal (l'interface le fait toutes les 2 s)."""
    try:
        reponse = requests.get(url_noeud(noeud, "/sante"), timeout=DELAI_MAX)
        return reponse.status_code == 200
    except requests.RequestException:
        return False


def index_des_noeuds_morts():
    vivants = en_parallele(noeud_est_vivant, NOEUDS)
    return {i for i, vivant in enumerate(vivants) if not vivant}


def morceaux_du_noeud(noeud):
    """Noms des morceaux présents sur un nœud, ou None s'il ne répond pas."""
    try:
        reponse = requests.get(url_noeud(noeud, "/liste"), timeout=DELAI_MAX)
        return set(reponse.json()["morceaux"])
    except (requests.RequestException, ValueError, KeyError):
        return None


def envoyer_morceau(operation, noeud, nom, contenu):
    """Envoie un morceau à un nœud. Renvoie True si le nœud l'a bien stocké."""
    reponse = requete_noeud(operation, "PUT", noeud, f"/morceau/{nom}", contenu)
    if reponse is None:
        journal(f"{noeud} ne répond pas (envoi de '{nom}' impossible)")
        return False
    return reponse.status_code == 201


def recuperer_morceau(operation, noeud, nom):
    """
    Demande un morceau à un nœud. Renvoie un couple (etat, contenu) :
        ("ok", octets)    le nœud a répondu avec le morceau
        ("absent", None)  le nœud est vivant mais n'a pas ce morceau
        ("mort", None)    le nœud ne répond pas
    """
    reponse = requete_noeud(operation, "GET", noeud, f"/morceau/{nom}")
    if reponse is None:
        journal(f"{noeud} ne répond pas")
        return "mort", None
    if reponse.status_code == 200:
        return "ok", reponse.content
    journal(f"{noeud} n'a pas le morceau '{nom}'")
    return "absent", None


def lire_selon_plan(operation, nom_fichier, codage, voulus, exclus):
    """
    Télécharge uniquement les morceaux nécessaires pour obtenir 'voulus'.

    exclus : index des morceaux qu'on sait illisibles (nœud mort...).
    Si un morceau du plan se révèle absent, on l'exclut et on recalcule
    un plan avec ce qui reste : on ne relit jamais un morceau déjà reçu.

    Renvoie (lus, exclus) : lus = {index: octets} de TOUT ce qui a été
    téléchargé. Lève ErreurDecodage si les morceaux restants ne suffisent pas.
    """
    lus, exclus = {}, set(exclus)
    while True:
        candidats = [i for i in range(N) if i not in exclus]
        plan = codage.plan_lecture(candidats, voulus)
        a_lire = [i for i in plan if i not in lus]
        if not a_lire:
            return lus, exclus

        def demander(index):
            return recuperer_morceau(operation, NOEUDS[index], nom_morceau(nom_fichier, index))

        for index, (etat, contenu) in zip(a_lire, en_parallele(demander, a_lire)):
            if etat == "ok":
                lus[index] = contenu
            else:
                exclus.add(index)


def octets(morceaux):
    return sum(len(m) for m in morceaux)


# ----------------------------------------------------------------------
# Routes : fichiers
# ----------------------------------------------------------------------
@app.post("/fichier/<nom>")
def ecrire_fichier(nom):
    if not FORMAT_NOM_VALIDE.match(nom):
        return reponse_erreur(f"Nom de fichier invalide : {nom}", 400)
    algo = request.args.get("algo", ALGO_PAR_DEFAUT)
    if algo not in CODAGES:
        return reponse_erreur(f"Algorithme inconnu : {algo} (choisir rs ou lrc)", 400)
    codage = CODAGES[algo]

    contenu = request.get_data()
    operation = journal_requetes.nouvelle_operation(
        f"Écriture de '{nom}' ({len(contenu)} octets, {algo.upper()})")

    donnees, taille_morceau = decouper(contenu)
    debut = time.perf_counter()
    morceaux = codage.encoder(donnees)
    temps_encodage = millisecondes_depuis(debut)
    journal(f"Écriture de '{nom}' en {algo.upper()} : {len(contenu)} octets -> "
            f"{N} morceaux de {taille_morceau} octets ({temps_encodage} ms d'encodage)")

    def envoyer(index):
        return envoyer_morceau(operation, NOEUDS[index], nom_morceau(nom, index), morceaux[index])

    succes = en_parallele(envoyer, range(N))
    stockes = [i for i in range(N) if succes[i]]
    noeuds_ok = [NOEUDS[i] for i in stockes]
    noeuds_echec = [NOEUDS[i] for i in range(N) if not succes[i]]
    mesures = {"taille": len(contenu), "temps_encodage_ms": temps_encodage,
               "octets_transferes": octets(morceaux[i] for i in stockes),
               "nb_pannes": len(noeuds_echec)}

    # Il ne suffit pas d'avoir k morceaux stockés : avec LRC, il faut que
    # ceux-là permettent de relire (ex. un groupe entier perdu = échec).
    if not codage.est_recuperable(stockes):
        message = (f"Écriture de '{nom}' impossible : les {len(noeuds_ok)} nœud(s) "
                   f"joignable(s) ne suffisent pas pour relire le fichier en {algo.upper()}")
        journal_requetes.terminer_operation(operation, False, message)
        metriques.enregistrer("ecriture", algo, nom, False, **mesures)
        return reponse_erreur(message, 503)

    enregistrer_metadonnees_fichier(nom, {
        "algo": algo,
        "taille": len(contenu),
        "taille_morceau": taille_morceau,
        "type": deviner_type(nom, request.content_type),
        "sha256": hashlib.sha256(contenu).hexdigest(),
    })
    metriques.enregistrer("ecriture", algo, nom, True, **mesures)
    bilan = (f"{len(noeuds_ok)}/{N} morceaux stockés ({taille_morceau} octets chacun)"
             + (f", échec sur {', '.join(noeuds_echec)}" if noeuds_echec else ""))
    journal_requetes.terminer_operation(operation, True, bilan)
    journal(f"'{nom}' écrit : {bilan}")
    return jsonify({"fichier": nom, "algo": algo, "taille": len(contenu),
                    "taille_morceau": taille_morceau, "temps_encodage_ms": temps_encodage,
                    "noeuds_ok": noeuds_ok, "noeuds_en_echec": noeuds_echec}), 201


@app.get("/fichier/<nom>")
def lire_fichier(nom):
    metadonnees = charger_metadonnees()
    if nom not in metadonnees:
        return reponse_erreur(f"Fichier inconnu : {nom}", 404)
    infos = metadonnees[nom]
    algo = algo_du_fichier(infos)
    codage = CODAGES[algo]

    operation = journal_requetes.nouvelle_operation(f"Lecture de '{nom}' ({algo.upper()})")
    morts = index_des_noeuds_morts()
    try:
        lus, exclus = lire_selon_plan(operation, nom, codage, range(K), morts)
    except ErreurDecodage as erreur:
        message = (f"Lecture de '{nom}' impossible en {algo.upper()} : {erreur}. "
                   f"Nœuds morts : {', '.join(NOEUDS[i] for i in sorted(morts)) or 'aucun'}")
        journal_requetes.terminer_operation(operation, False, message)
        metriques.enregistrer("lecture", algo, nom, False, taille=infos["taille"],
                              morceaux_lus=0, octets_transferes=0, nb_pannes=len(morts))
        return reponse_erreur(message, 503)

    debut = time.perf_counter()
    donnees, _nb_utilises = codage.decoder(lus)
    temps_decodage = millisecondes_depuis(debut)
    contenu = b"".join(donnees)[:infos["taille"]]   # retire le padding

    metriques.enregistrer("lecture", algo, nom, True, taille=infos["taille"],
                          temps_decodage_ms=temps_decodage, morceaux_lus=len(lus),
                          octets_transferes=octets(lus.values()), nb_pannes=len(exclus))

    donnees_perdues = [i for i in range(K) if i in exclus]
    if donnees_perdues:
        noms = ", ".join(codage.nom_morceau(i) for i in donnees_perdues)
        bilan = f"{len(lus)} morceaux lus, {noms} reconstruit(s) en {temps_decodage} ms"
    else:
        bilan = f"{len(lus)} morceaux lus, lecture directe (aucun décodage)"
    journal_requetes.terminer_operation(operation, True, bilan)
    journal(f"'{nom}' : {bilan}")

    entetes = {"Content-Type": infos.get("type", "application/octet-stream"),
               "X-Algorithme": algo,
               "X-Morceaux-Lus": str(len(lus)),
               "X-Octets-Transferes": str(octets(lus.values())),
               "X-Temps-Decodage-Ms": str(temps_decodage),
               "X-Noeuds-Morts": ",".join(NOEUDS[i] for i in sorted(morts)),
               "X-Donnees-Reconstruites": ",".join(codage.nom_morceau(i) for i in donnees_perdues)}
    return contenu, 200, entetes


@app.get("/fichiers")
def lister_fichiers():
    metadonnees = charger_metadonnees()
    return jsonify([{"nom": nom, **infos, "algo": algo_du_fichier(infos)}
                    for nom, infos in sorted(metadonnees.items())])


@app.errorhandler(413)
def fichier_trop_gros(_erreur):
    return reponse_erreur(f"Fichier trop gros (maximum {TAILLE_MAX_FICHIER // 1024 // 1024} Mo)", 413)


# ----------------------------------------------------------------------
# Routes : état et réparation
# ----------------------------------------------------------------------
@app.get("/etat")
def etat():
    vivants = en_parallele(noeud_est_vivant, NOEUDS)
    etats = {noeud: ("vivant" if ok else "mort") for noeud, ok in zip(NOEUDS, vivants)}
    return jsonify({"noeuds": etats, "nb_vivants": sum(vivants), "k": K, "m": N - K})


def reparer_fichier(operation, nom, infos, contenus_noeuds):
    """
    Reconstruit les morceaux de 'nom' absents des nœuds vivants.

    contenus_noeuds[i] : noms des morceaux du nœud i (None s'il est mort).
    Avec LRC, un seul morceau absent dans un groupe se répare en lisant
    seulement 3 morceaux : c'est plan_lecture() qui choisit.
    """
    algo = algo_du_fichier(infos)
    codage = CODAGES[algo]
    morts = {i for i, contenu in enumerate(contenus_noeuds) if contenu is None}
    absents = [i for i, contenu in enumerate(contenus_noeuds)
               if contenu is not None and nom_morceau(nom, i) not in contenu]
    rapport = {"algo": algo, "repares": [], "noeuds_morts": [NOEUDS[i] for i in sorted(morts)]}
    if not absents:
        return rapport

    try:
        lus, _exclus = lire_selon_plan(operation, nom, codage, absents, morts | set(absents))
    except ErreurDecodage as erreur:
        rapport["erreur"] = str(erreur)
        journal(f"'{nom}' irréparable pour l'instant : {erreur}")
        metriques.enregistrer("reparation", algo, nom, False, taille=infos["taille"],
                              nb_pannes=len(morts) + len(absents), morceaux_repares=0)
        return rapport

    debut = time.perf_counter()
    reconstruits, _nb_utilises = codage.reconstruire(lus, absents)
    temps_decodage = millisecondes_depuis(debut)

    octets_envoyes = 0
    for index in absents:
        if envoyer_morceau(operation, NOEUDS[index], nom_morceau(nom, index), reconstruits[index]):
            rapport["repares"].append(NOEUDS[index])
            octets_envoyes += len(reconstruits[index])
            journal(f"'{nom}' : {codage.nom_morceau(index)} reconstruit sur {NOEUDS[index]} "
                    f"({len(lus)} morceaux lus)")

    metriques.enregistrer("reparation", algo, nom, True, taille=infos["taille"],
                          temps_decodage_ms=temps_decodage, morceaux_lus=len(lus),
                          octets_transferes=octets(lus.values()) + octets_envoyes,
                          nb_pannes=len(morts) + len(absents),
                          morceaux_repares=len(rapport["repares"]))
    return rapport


@app.post("/reparer")
def reparer():
    journal("Réparation demandée")
    operation = journal_requetes.nouvelle_operation("Réparation de tous les fichiers")
    # Une seule requête /liste par nœud pour savoir ce qui manque, au lieu
    # de télécharger tous les morceaux de tous les fichiers.
    contenus_noeuds = en_parallele(morceaux_du_noeud, NOEUDS)
    rapports = {nom: reparer_fichier(operation, nom, infos, contenus_noeuds)
                for nom, infos in charger_metadonnees().items()}
    nb_repares = sum(len(r["repares"]) for r in rapports.values())
    nb_irreparables = sum(1 for r in rapports.values() if "erreur" in r)

    bilan = f"{nb_repares} morceau(x) reconstruit(s)"
    if nb_irreparables:
        bilan += f", {nb_irreparables} fichier(s) irréparable(s) pour l'instant"
    journal_requetes.terminer_operation(operation, nb_irreparables == 0, bilan)
    journal(f"Réparation terminée : {bilan}")
    return jsonify({"morceaux_repares": nb_repares, "fichiers": rapports})


# ----------------------------------------------------------------------
# Routes : métriques
# ----------------------------------------------------------------------
def theorique():
    """Propriétés exactes de chaque code (calculées une seule fois au premier appel)."""
    if not _cache_theorique:
        for nom, codage in CODAGES.items():
            _cache_theorique[nom] = {"nom_complet": nom_complet(nom),
                                     **proprietes_theoriques(codage)}
    return _cache_theorique


def nom_complet(algo):
    return {"rs": "Reed-Solomon RS(6, 4)", "lrc": "LRC(6, 2, 2)"}[algo]


@app.get("/metriques")
def lire_metriques():
    entrees = metriques.charger()
    return jsonify({"nb_entrees": len(entrees),
                    "mesure": metriques.resumer(entrees, ALGORITHMES),
                    "theorique": theorique(),
                    "dernieres": entrees[-20:]})


@app.delete("/metriques")
def effacer_metriques():
    metriques.effacer()
    journal("Métriques remises à zéro")
    return jsonify({"ok": True})


# ----------------------------------------------------------------------
# Routes : interface web
# ----------------------------------------------------------------------
@app.get("/")
def page_interface():
    return send_file(PAGE_INTERFACE)


@app.get("/comparaison")
def page_comparaison():
    return send_file(PAGE_COMPARAISON)


def etat_detaille(index):
    noeud = NOEUDS[index]
    vivant = noeud_est_vivant(noeud)
    contenu = morceaux_du_noeud(noeud) if vivant else None
    return {"nom": noeud, "role": role_du_noeud(index),
            "conteneur": pilote_docker.etat_conteneur(noeud),
            "vivant": vivant,
            "morceaux": len(contenu) if contenu is not None else None}


@app.get("/noeuds")
def etat_des_noeuds():
    noeuds = en_parallele(etat_detaille, range(N))
    vivants = [i for i, noeud in enumerate(noeuds) if noeud["vivant"]]
    # Pour LRC, savoir si on peut relire dépend de QUELS nœuds sont tombés,
    # pas seulement de combien : on pose la question au code lui-même.
    lisible = {nom: codage.est_recuperable(vivants) for nom, codage in CODAGES.items()}
    return jsonify({"k": K, "n": N,
                    "algorithmes": {nom: nom_complet(nom) for nom in ALGORITHMES},
                    "lisible": lisible,
                    "docker_disponible": pilote_docker.docker_disponible(),
                    "noeuds": noeuds})


# action demandée dans l'URL -> (fonction de pilote_docker, titre pour le journal)
ACTIONS_NOEUD = {
    "panne": (pilote_docker.arreter, "Mise en panne de {} (docker stop)"),
    "demarrer": (pilote_docker.demarrer, "Redémarrage de {} (docker start)"),
    "vider": (pilote_docker.vider_disque, "Disque de {} vidé (perte des morceaux)"),
}


@app.post("/noeuds/<nom>/<action>")
def agir_sur_noeud(nom, action):
    if nom not in NOEUDS or action not in ACTIONS_NOEUD:
        return reponse_erreur(f"Action inconnue : {action} sur {nom}", 404)

    fonction, titre = ACTIONS_NOEUD[action]
    operation = journal_requetes.nouvelle_operation(titre.format(nom))
    try:
        fonction(nom)
    except Exception as erreur:          # Docker injoignable, conteneur absent...
        journal_requetes.terminer_operation(operation, False, f"Échec : {erreur}")
        return reponse_erreur(f"Impossible de piloter {nom} : {erreur}", 500)

    journal(titre.format(nom))
    journal_requetes.terminer_operation(operation, True, "fait")
    return jsonify({"noeud": nom, "action": action, "ok": True})


@app.get("/journal")
def lire_journal():
    apres = request.args.get("apres", default=0, type=int)
    return jsonify(journal_requetes.entrees_apres(apres))


if __name__ == "__main__":
    journal(f"démarrage : {', '.join(nom_complet(a) for a in ALGORITHMES)}, "
            f"nœuds = {', '.join(NOEUDS)}")
    journal("interface web : http://localhost:8000/  -  comparaison : /comparaison")
    app.run(host="0.0.0.0", port=8000, threaded=True)
