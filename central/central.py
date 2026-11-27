"""
Nœud central (coordinateur) de la simulation distribuée.

Le central ne garde aucun morceau : il découpe et encode les fichiers
avec le module Reed-Solomon du projet, puis envoie le morceau numéro i
au nœud numéro i+1 (noeud1 .. noeud10) par HTTP.

    morceaux 0..5 -> noeud1..noeud6   : données (code systématique)
    morceaux 6..9 -> noeud7..noeud10  : parités

Il mémorise seulement les métadonnées de chaque fichier (taille
d'origine, taille d'un morceau, type, SHA-256) dans
/meta/metadonnees.json, pour retirer le padding à la lecture et savoir
quoi réparer.

API (port 8000) :
    POST /fichier/<nom>          écrit un fichier (corps = contenu)
    GET  /fichier/<nom>          relit un fichier, même avec des nœuds en panne
    GET  /fichiers               liste des fichiers stockés
    GET  /etat                   quels nœuds sont vivants
    POST /reparer                recrée les morceaux perdus sur les nœuds vivants

Interface web (http://localhost:8000/) :
    GET  /                       la page HTML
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
import pilote_docker
from reed_solomon import ReedSolomon

# ----------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------
K = 6                      # morceaux de données
M = 4                      # morceaux de parité -> tolère M pannes
N = K + M                  # nombre total de nœuds
NOEUDS = [f"noeud{i}" for i in range(1, N + 1)]
PORT_NOEUD = 5000
DELAI_MAX = 1.0            # secondes avant de considérer un nœud comme mort
TAILLE_MAX_FICHIER = 5 * 1024 * 1024   # Reed-Solomon en Python pur : ~2 s par Mo
FICHIER_META = os.environ.get("FICHIER_META", "/meta/metadonnees.json")
PAGE_INTERFACE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "interface.html")

FORMAT_NOM_VALIDE = re.compile(r"^[A-Za-z0-9._-]+$")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = TAILLE_MAX_FICHIER
codeur = ReedSolomon(K, M)
verrou_meta = threading.Lock()   # Flask traite les requêtes en parallèle


def journal(message):
    print(f"[Central] {message}", flush=True)


def reponse_erreur(message, code):
    journal(f"ERREUR {code} : {message}")
    return jsonify({"erreur": message}), code


def role_du_noeud(index):
    """'donnée 0'..'donnée 5' pour noeud1..6, 'parité 0'..'parité 3' pour noeud7..10."""
    return f"donnée {index}" if index < K else f"parité {index - K}"


# ----------------------------------------------------------------------
# Métadonnées (taille d'origine de chaque fichier, etc.)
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


def nombre_morceaux_du_noeud(noeud):
    try:
        reponse = requests.get(url_noeud(noeud, "/liste"), timeout=DELAI_MAX)
        return len(reponse.json()["morceaux"])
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


def collecter_morceaux(operation, nom_fichier):
    """
    Interroge les N nœuds. Renvoie :
        disponibles : {index du morceau: octets}
        absents     : index des morceaux manquants sur des nœuds vivants
        morts       : noms des nœuds qui ne répondent pas
    """
    def demander(index):
        return recuperer_morceau(operation, NOEUDS[index], nom_morceau(nom_fichier, index))

    resultats = en_parallele(demander, range(N))

    disponibles, absents, morts = {}, [], []
    for index, (etat, contenu) in enumerate(resultats):
        if etat == "ok":
            disponibles[index] = contenu
        elif etat == "absent":
            absents.append(index)
        else:
            morts.append(NOEUDS[index])
    return disponibles, absents, morts


# ----------------------------------------------------------------------
# Routes : fichiers
# ----------------------------------------------------------------------
@app.post("/fichier/<nom>")
def ecrire_fichier(nom):
    if not FORMAT_NOM_VALIDE.match(nom):
        return reponse_erreur(f"Nom de fichier invalide : {nom}", 400)

    contenu = request.get_data()
    operation = journal_requetes.nouvelle_operation(
        f"Écriture de '{nom}' ({len(contenu)} octets)")

    donnees, taille_morceau = decouper(contenu)
    morceaux = codeur.encoder(donnees)
    journal(f"Écriture de '{nom}' : {len(contenu)} octets -> "
            f"{K} données + {M} parités de {taille_morceau} octets")

    def envoyer(index):
        return envoyer_morceau(operation, NOEUDS[index], nom_morceau(nom, index), morceaux[index])

    succes = en_parallele(envoyer, range(N))
    noeuds_ok = [NOEUDS[i] for i in range(N) if succes[i]]
    noeuds_echec = [NOEUDS[i] for i in range(N) if not succes[i]]

    if len(noeuds_ok) < K:
        message = (f"Écriture de '{nom}' impossible : seulement {len(noeuds_ok)} nœud(s) "
                   f"joignable(s), il en faut au moins {K}")
        journal_requetes.terminer_operation(operation, False, message)
        return reponse_erreur(message, 503)

    enregistrer_metadonnees_fichier(nom, {
        "taille": len(contenu),
        "taille_morceau": taille_morceau,
        "type": deviner_type(nom, request.content_type),
        "sha256": hashlib.sha256(contenu).hexdigest(),
    })
    bilan = (f"{len(noeuds_ok)}/{N} morceaux stockés ({taille_morceau} octets chacun)"
             + (f", échec sur {', '.join(noeuds_echec)}" if noeuds_echec else ""))
    journal_requetes.terminer_operation(operation, True, bilan)
    journal(f"'{nom}' écrit : {bilan}")
    return jsonify({"fichier": nom, "taille": len(contenu),
                    "taille_morceau": taille_morceau,
                    "noeuds_ok": noeuds_ok, "noeuds_en_echec": noeuds_echec}), 201


@app.get("/fichier/<nom>")
def lire_fichier(nom):
    metadonnees = charger_metadonnees()
    if nom not in metadonnees:
        return reponse_erreur(f"Fichier inconnu : {nom}", 404)

    operation = journal_requetes.nouvelle_operation(f"Lecture de '{nom}'")
    disponibles, _, morts = collecter_morceaux(operation, nom)
    if len(disponibles) < K:
        message = (f"Lecture de '{nom}' impossible : {len(disponibles)} morceau(x) "
                   f"disponible(s) sur {N}, il en faut au moins {K}. "
                   f"Nœuds morts : {', '.join(morts) or 'aucun'}")
        journal_requetes.terminer_operation(operation, False, message)
        return reponse_erreur(message, 503)

    donnees = codeur.decoder(disponibles)
    contenu = b"".join(donnees)[:metadonnees[nom]["taille"]]   # retire le padding

    donnees_perdues = [i for i in range(K) if i not in disponibles]
    if donnees_perdues:
        bilan = (f"{len(disponibles)}/{N} morceaux reçus, morceaux de données "
                 f"{donnees_perdues} reconstruits par décodage")
    else:
        bilan = f"{len(disponibles)}/{N} morceaux reçus, lecture directe (aucun décodage)"
    journal_requetes.terminer_operation(operation, True, bilan)
    journal(f"'{nom}' : {bilan}")

    entetes = {"Content-Type": metadonnees[nom].get("type", "application/octet-stream"),
               "X-Morceaux-Disponibles": str(len(disponibles)),
               "X-Noeuds-Morts": ",".join(morts),
               "X-Donnees-Reconstruites": ",".join(map(str, donnees_perdues))}
    return contenu, 200, entetes


@app.get("/fichiers")
def lister_fichiers():
    metadonnees = charger_metadonnees()
    return jsonify([{"nom": nom, **infos} for nom, infos in sorted(metadonnees.items())])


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
    return jsonify({"noeuds": etats, "nb_vivants": sum(vivants), "k": K, "m": M})


def reparer_fichier(operation, nom):
    """Reconstruit les morceaux de nom absents des nœuds vivants. Renvoie un rapport."""
    disponibles, absents, morts = collecter_morceaux(operation, nom)
    rapport = {"repares": [], "noeuds_morts": morts}

    if not absents:
        return rapport
    if len(disponibles) < K:
        rapport["erreur"] = (f"seulement {len(disponibles)} morceau(x) disponible(s), "
                             f"il en faut {K}")
        journal(f"'{nom}' irréparable pour l'instant : {rapport['erreur']}")
        return rapport

    for index in absents:
        morceau = codeur.reconstruire_morceau(disponibles, index)
        if envoyer_morceau(operation, NOEUDS[index], nom_morceau(nom, index), morceau):
            rapport["repares"].append(NOEUDS[index])
            journal(f"'{nom}' : morceau {index} reconstruit sur {NOEUDS[index]}")
    return rapport


@app.post("/reparer")
def reparer():
    journal("Réparation demandée")
    operation = journal_requetes.nouvelle_operation("Réparation de tous les fichiers")
    rapports = {nom: reparer_fichier(operation, nom) for nom in charger_metadonnees()}
    nb_repares = sum(len(r["repares"]) for r in rapports.values())
    nb_irreparables = sum(1 for r in rapports.values() if "erreur" in r)

    bilan = f"{nb_repares} morceau(x) reconstruit(s)"
    if nb_irreparables:
        bilan += f", {nb_irreparables} fichier(s) irréparable(s) pour l'instant"
    journal_requetes.terminer_operation(operation, nb_irreparables == 0, bilan)
    journal(f"Réparation terminée : {bilan}")
    return jsonify({"morceaux_repares": nb_repares, "fichiers": rapports})


# ----------------------------------------------------------------------
# Routes : interface web
# ----------------------------------------------------------------------
@app.get("/")
def page_interface():
    return send_file(PAGE_INTERFACE)


def etat_detaille(index):
    noeud = NOEUDS[index]
    vivant = noeud_est_vivant(noeud)
    return {"nom": noeud, "role": role_du_noeud(index),
            "conteneur": pilote_docker.etat_conteneur(noeud),
            "vivant": vivant,
            "morceaux": nombre_morceaux_du_noeud(noeud) if vivant else None}


@app.get("/noeuds")
def etat_des_noeuds():
    return jsonify({"k": K, "m": M,
                    "docker_disponible": pilote_docker.docker_disponible(),
                    "noeuds": en_parallele(etat_detaille, range(N))})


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
    journal(f"démarrage : k={K}, m={M}, nœuds = {', '.join(NOEUDS)}")
    journal("interface web : http://localhost:8000/")
    app.run(host="0.0.0.0", port=8000, threaded=True)
