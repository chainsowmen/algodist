"""
Nœud central (coordinateur) de la simulation distribuée.

Le central ne garde aucun morceau : il découpe et encode les fichiers
avec Reed-Solomon RS(6, 4) OU avec LRC(6, 2, 2) (au choix, fichier par
fichier), puis envoie le morceau numéro i au nœud numéro i+1
(noeud1 .. noeud10) par HTTP.

                  noeud1..6   noeud7  noeud8  noeud9  noeud10
    RS(6, 4)   :  D1..D6      P1      P2      P3      P4      (4 parités globales)
    LRC(6,2,2) :  D1..D6      P1      P2      Q1      Q2      (P = locales, Q = globales)

Il garde seulement les MÉTADONNÉES de chaque fichier, une par fichier
dans /meta/<id>.json (voir metadonnees.py), écrites AVANT tout envoi.
Une image est stockée sous forme de pixels bruts découpés en lignes
entrelacées, ce qui permet un mode dégradé lisible (voir restitution.py).

Lecture économe : le central demande d'abord quels nœuds sont vivants
(/sante, requête légère), puis ne télécharge QUE les morceaux du plan
de lecture du code (codage.plan_lecture). Ce n'est qu'en cas d'échec
(trop de pannes) qu'il lit tout ce qui reste, pour le mode dégradé.

API (port 8000) :
    POST /fichier?algo=rs|lrc          envoie un fichier (formulaire "fichier",
                                       ou corps brut avec &nom=...)
    GET  /fichier/<id>                 relit le fichier : JSON avec statut
                                       (intact, degrade, perdu) et liens
    GET  /telecharger/<id>/<version>   fichier, brute, interpolee ou original
    GET  /fichiers                     liste des fichiers (résumé des métadonnées)
    GET  /metadonnees/<id>             métadonnées complètes d'un fichier
    DELETE /fichier/<id>               supprime un fichier (métadonnées + morceaux)
    DELETE /fichiers                   supprime TOUS les fichiers
    GET  /etat                         nœuds vivants et morceaux de chacun
    POST /noeud/<n>/panne              docker stop  noeud<n>
    POST /noeud/<n>/relancer           docker start noeud<n>
    POST /noeud/<n>/vider              efface le disque de noeud<n>
    POST /reparer                      recrée les morceaux manquants (local si LRC)
    GET  /metriques                    mesures par algorithme (+ DELETE pour effacer)
    GET  /journal?apres=<n>            requêtes envoyées aux nœuds (en direct)

Pages web : / (interface) et /comparaison (graphiques RS / LRC).
"""

import mimetypes
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor

import requests
from flask import Flask, jsonify, request, send_file

import images
import journal_requetes
import metadonnees
import metriques
import pilote_docker
import restitution
from codage import ALGORITHMES, ErreurDecodage, fabrique_codage, proprietes_theoriques

# ----------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------
CODAGES = {nom: fabrique_codage(nom) for nom in ALGORITHMES}
ALGO_PAR_DEFAUT = "rs"
K = 6                      # morceaux de données (les mêmes pour les deux codes)
N = 10                     # nombre total de nœuds
assert all(c.k == K and c.n == N for c in CODAGES.values()), "un morceau par nœud"

NOEUDS = [f"noeud{i}" for i in range(1, N + 1)]
PORT_NOEUD = 5000
DELAI_MAX = 1.0            # secondes avant de considérer un nœud comme mort
TAILLE_MAX_FICHIER = 5 * 1024 * 1024   # codage en Python pur : ~2 s par Mo
DOSSIER = os.path.dirname(os.path.abspath(__file__))
PAGE_INTERFACE = os.path.join(DOSSIER, "interface.html")
PAGE_COMPARAISON = os.path.join(DOSSIER, "comparaison.html")
VERSIONS = ("fichier", "brute", "interpolee", "original")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = TAILLE_MAX_FICHIER + 64 * 1024   # + en-têtes du formulaire
app.json.sort_keys = False       # garder l'ordre des champs : métadonnées plus lisibles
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
    return " · ".join(f"{nom.upper()} : {codage.nom_morceau(index)}"
                      for nom, codage in CODAGES.items())


def codage_du_fichier(meta):
    """Le code du fichier, recréé à partir des paramètres écrits dans ses métadonnées."""
    codage = CODAGES[meta["algorithme"]]
    if codage.parametres() == meta["parametres"]:
        return codage                 # cas habituel : pas besoin de le reconstruire
    return fabrique_codage(meta["algorithme"], meta["parametres"])


def nom_morceau(id_fichier, index):
    """Nom sous lequel le morceau numéro index est rangé sur son nœud."""
    return f"{id_fichier}.morceau{index}"


def octets(morceaux):
    return sum(len(m) for m in morceaux)


# ----------------------------------------------------------------------
# Fichiers annexes rangés à côté des métadonnées
# ----------------------------------------------------------------------
def chemin_reference(id_fichier):
    """Copie réduite de l'image d'origine : seulement pour l'affichage côte à côte."""
    return os.path.join(metadonnees.DOSSIER_META, "references", f"{id_fichier}.png")


def chemin_version(id_fichier, version):
    """Dernière version restituée d'un fichier (écrasée à chaque lecture)."""
    if version == "original":
        return chemin_reference(id_fichier)
    return os.path.join(metadonnees.DOSSIER_META, "restitutions", id_fichier, f"{version}.bin")


def ecrire_fichier_annexe(chemin, contenu):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "wb") as fichier:
        fichier.write(contenu)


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
        resultat, nb_octets = "ne répond pas", 0
    elif methode == "PUT":
        resultat, nb_octets = reponse.status_code, len(donnees)
    elif methode == "DELETE":
        resultat, nb_octets = reponse.status_code, 0
    else:
        resultat = reponse.status_code
        nb_octets = len(reponse.content) if reponse.status_code == 200 else 0
    journal_requetes.ajouter_requete(operation, methode, noeud, chemin,
                                     resultat, nb_octets, duree)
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


def recuperer_morceau(operation, meta, index):
    """
    Demande un morceau à son nœud et vérifie son hash. Renvoie (etat, contenu) :
        ("ok", octets)     morceau reçu et intact
        ("absent", None)   nœud vivant mais morceau absent... ou corrompu
        ("mort", None)     le nœud ne répond pas
    """
    noeud = NOEUDS[index]
    reponse = requete_noeud(operation, "GET", noeud, f"/morceau/{nom_morceau(meta['id'], index)}")
    if reponse is None:
        return "mort", None
    if reponse.status_code != 200:
        journal(f"{noeud} n'a pas le morceau {index} de '{meta['nom']}'")
        return "absent", None
    # Un morceau corrompu fausserait TOUT le décodage : on le traite comme perdu.
    if metadonnees.sha256(reponse.content) != meta["morceaux"][index]["sha256"]:
        journal(f"{noeud} : morceau {index} de '{meta['nom']}' corrompu (hash différent), ignoré")
        return "absent", None
    return "ok", reponse.content


def telecharger(operation, meta, indices, lus, exclus):
    """Télécharge en parallèle ; range chaque morceau dans lus ou son index dans exclus."""
    resultats = en_parallele(lambda index: recuperer_morceau(operation, meta, index), indices)
    for index, (etat, contenu) in zip(indices, resultats):
        if etat == "ok":
            lus[index] = contenu
        else:
            exclus.add(index)


def lire_selon_plan(operation, meta, codage, voulus, lus, exclus):
    """
    Télécharge uniquement les morceaux nécessaires pour obtenir 'voulus'.

    lus (dict) et exclus (set) sont complétés au fur et à mesure : si un
    morceau du plan se révèle absent, on l'exclut et on recalcule un plan
    avec ce qui reste, sans jamais relire un morceau déjà reçu. En cas
    d'échec (ErreurDecodage), l'appelant garde ce qui a déjà été lu.
    """
    while True:
        candidats = [i for i in range(N) if i not in exclus]
        plan = codage.plan_lecture(candidats, voulus)
        a_lire = [i for i in plan if i not in lus]
        if not a_lire:
            return
        telecharger(operation, meta, a_lire, lus, exclus)


# ----------------------------------------------------------------------
# Écriture d'un fichier
# ----------------------------------------------------------------------
def nom_propre(nom):
    """Nom affiché et proposé au téléchargement (sans chemin, longueur limitée)."""
    nom = os.path.basename((nom or "").replace("\\", "/")).strip()
    return nom[:200] or "sans_nom"


def deviner_type(nom, type_recu):
    """Type MIME : celui du navigateur s'il est précis, sinon d'après l'extension."""
    imprecis = (None, "", "application/octet-stream", "application/x-www-form-urlencoded")
    if type_recu not in imprecis:
        return type_recu
    return mimetypes.guess_type(nom)[0] or "application/octet-stream"


def contenu_envoye():
    """
    (nom, contenu, type) depuis un formulaire (champ "fichier") ou un corps brut.

    On ne touche à request.files que pour un vrai formulaire multipart :
    sinon Flask analyserait le corps comme un formulaire (curl --data-binary
    envoie "application/x-www-form-urlencoded") et le consommerait, et
    get_data() renverrait un contenu vide.
    """
    fichier = request.files.get("fichier") if request.mimetype == "multipart/form-data" else None
    if fichier is not None:
        nom = nom_propre(fichier.filename)
        return nom, fichier.read(), deviner_type(nom, fichier.mimetype)
    nom = nom_propre(request.args.get("nom"))
    return nom, request.get_data(), deviner_type(nom, request.mimetype)


@app.post("/fichier")
def ecrire_fichier():
    algo = request.args.get("algo", ALGO_PAR_DEFAUT)
    if algo not in CODAGES:
        return reponse_erreur(f"Algorithme inconnu : {algo} (choisir rs ou lrc)", 400)
    codage = CODAGES[algo]
    nom, contenu, type_mime = contenu_envoye()
    if len(contenu) > TAILLE_MAX_FICHIER:
        return fichier_trop_gros(None)

    try:
        meta, morceaux, temps_encodage = metadonnees.preparer(nom, contenu, type_mime, codage, NOEUDS)
    except metadonnees.ImageTropGrande as erreur:
        return reponse_erreur(str(erreur), 413)

    # 1) Les métadonnées d'abord, AVANT le moindre envoi (voir metadonnees.py).
    metadonnees.ecrire(meta)
    if meta["image"]:
        ecrire_fichier_annexe(chemin_reference(meta["id"]), images.vignette_png(contenu))

    # 2) Puis les morceaux, en parallèle.
    operation = journal_requetes.nouvelle_operation(
        f"Écriture de '{nom}' ({len(contenu)} octets, {algo.upper()})")
    journal(f"Écriture de '{nom}' [{meta['id']}] en {algo.upper()} ({meta['decoupage']}) : "
            f"{N} morceaux de {meta['taille_morceau']} octets ({temps_encodage} ms d'encodage)")

    def envoyer(index):
        return envoyer_morceau(operation, NOEUDS[index], nom_morceau(meta["id"], index), morceaux[index])

    succes = en_parallele(envoyer, range(N))
    stockes = [i for i in range(N) if succes[i]]

    # 3) On note les morceaux confirmés ; "complet" seulement s'ils y sont tous.
    metadonnees.confirmer(meta, stockes)
    metadonnees.ecrire(meta)

    noeuds_echec = [NOEUDS[i] for i in range(N) if not succes[i]]
    lisible = codage.est_recuperable(stockes)
    metriques.enregistrer("ecriture", algo, nom, lisible, taille=len(contenu),
                          temps_encodage_ms=temps_encodage,
                          octets_transferes=octets(morceaux[i] for i in stockes),
                          nb_pannes=len(noeuds_echec),
                          statut="complet" if meta["complet"] else "incomplet")
    bilan = (f"{len(stockes)}/{N} morceaux confirmés"
             + (f", échec sur {', '.join(noeuds_echec)}" if noeuds_echec else ""))
    journal_requetes.terminer_operation(operation, lisible, bilan)
    journal(f"'{nom}' écrit : {bilan}")

    reponse = {"id": meta["id"], "nom": nom, "algo": algo, "complet": meta["complet"],
               "taille": len(contenu), "taille_morceau": meta["taille_morceau"],
               "decoupage": meta["decoupage"], "temps_encodage_ms": temps_encodage,
               "noeuds_ok": [NOEUDS[i] for i in stockes], "noeuds_en_echec": noeuds_echec,
               "metadonnees": f"/metadonnees/{meta['id']}"}
    if not lisible:
        reponse["avertissement"] = ("Trop peu de nœuds joignables : le fichier ne pourra être "
                                    "relu qu'en mode dégradé tant qu'il n'est pas réparé.")
    return jsonify(reponse), 201


@app.errorhandler(413)
def fichier_trop_gros(_erreur):
    return reponse_erreur(f"Fichier trop gros (maximum {TAILLE_MAX_FICHIER // 1024 // 1024} Mo)", 413)


# ----------------------------------------------------------------------
# Lecture d'un fichier (normale, puis dégradée si nécessaire)
# ----------------------------------------------------------------------
def recuperer_donnees(operation, meta, codage, morts):
    """
    Renvoie ({index: octets} des morceaux de données retrouvés, morceaux lus).

    a) Lecture normale : on ne télécharge que le plan de lecture, puis on décode.
    b) Si c'est impossible, mode dégradé : on télécharge TOUT ce qui reste,
       et on récupère tout ce qui peut l'être (decoder_partiel ne lève
       jamais d'exception, au pire il renvoie un dictionnaire vide).
    """
    lus, exclus = {}, set(morts)
    try:
        lire_selon_plan(operation, meta, codage, range(K), lus, exclus)
        donnees, _nb_lus = codage.decoder(lus)
        recuperees = dict(enumerate(donnees))
    except ErreurDecodage:
        reste = [i for i in range(N) if i not in lus and i not in exclus]
        telecharger(operation, meta, reste, lus, exclus)
        recuperees = codage.decoder_partiel(lus)
    return garder_morceaux_verifies(meta, recuperees), lus


def garder_morceaux_verifies(meta, recuperees):
    """Chaque morceau de données reconstruit doit avoir le hash noté à l'écriture."""
    return {j: contenu for j, contenu in recuperees.items()
            if metadonnees.sha256(contenu) == meta["morceaux"][j]["sha256"]}


def sauvegarder_versions(meta, versions):
    """Range les versions restituées et renvoie leurs liens de téléchargement."""
    liens = {}
    for version, contenu in versions.items():
        ecrire_fichier_annexe(chemin_version(meta["id"], version), contenu)
        liens[version] = f"/telecharger/{meta['id']}/{version}"
    if meta["image"] and os.path.exists(chemin_reference(meta["id"])):
        liens["original"] = f"/telecharger/{meta['id']}/original"
    return liens


@app.get("/fichier/<id_fichier>")
def lire_fichier(id_fichier):
    meta = metadonnees.lire(id_fichier)
    if meta is None:
        return reponse_erreur(f"Fichier inconnu : {id_fichier}", 404)
    codage = codage_du_fichier(meta)
    algo = meta["algorithme"]

    operation = journal_requetes.nouvelle_operation(f"Lecture de '{meta['nom']}' ({algo.upper()})")
    morts = index_des_noeuds_morts()
    debut = time.perf_counter()
    recuperees, lus = recuperer_donnees(operation, meta, codage, morts)
    resultat = restitution.restituer(meta, recuperees)
    temps_decodage = millisecondes_depuis(debut)   # inclut les téléchargements
    liens = sauvegarder_versions(meta, resultat.pop("versions"))

    noms_perdus = [codage.nom_morceau(i) for i in resultat["morceaux_perdus"]]
    metriques.enregistrer("lecture", algo, meta["nom"], resultat["statut"] == "intact",
                          taille=meta["taille"], temps_decodage_ms=temps_decodage,
                          morceaux_lus=len(lus), octets_transferes=octets(lus.values()),
                          nb_pannes=len(morts), statut=resultat["statut"],
                          pourcentage_recupere=resultat["pourcentage_recupere"])
    bilan = (f"{resultat['statut']} : {resultat['pourcentage_recupere']} % récupéré, "
             f"{len(lus)} morceaux lus"
             + (f", données perdues : {', '.join(noms_perdus)}" if noms_perdus else ""))
    journal_requetes.terminer_operation(operation, resultat["statut"] == "intact", bilan)
    journal(f"'{meta['nom']}' : {bilan}")

    return jsonify({"id": meta["id"], "nom": meta["nom"], "algo": algo, **resultat,
                    "morceaux_perdus": noms_perdus, "liens": liens,
                    "morceaux_lus": len(lus), "octets_transferes": octets(lus.values()),
                    "temps_decodage_ms": temps_decodage,
                    "noeuds_morts": [NOEUDS[i] for i in sorted(morts)]})


@app.get("/telecharger/<id_fichier>/<version>")
def telecharger_version(id_fichier, version):
    meta = metadonnees.lire(id_fichier)
    if meta is None or version not in VERSIONS:
        return reponse_erreur(f"Version inconnue : {id_fichier}/{version}", 404)
    chemin = chemin_version(id_fichier, version)
    if not os.path.exists(chemin):
        return reponse_erreur("Rien à télécharger : relisez d'abord le fichier (GET /fichier/<id>)", 404)
    nom, type_mime = restitution.nom_et_type(meta, version)
    return send_file(chemin, mimetype=type_mime, download_name=nom,
                     as_attachment=request.args.get("telecharger") == "1")


@app.get("/fichiers")
def lister_fichiers():
    return jsonify([metadonnees.resume(meta) for meta in metadonnees.lister()])


@app.get("/metadonnees/<id_fichier>")
def lire_metadonnees(id_fichier):
    meta = metadonnees.lire(id_fichier)
    if meta is None:
        return reponse_erreur(f"Fichier inconnu : {id_fichier}", 404)
    return jsonify(meta)


# ----------------------------------------------------------------------
# Suppression
# ----------------------------------------------------------------------
def supprimer_morceau(operation, id_fichier, index):
    """
    Demande au nœud d'effacer le morceau. Un 404 compte comme un succès :
    le morceau n'est plus là, c'est ce qu'on voulait (disque vidé, etc.).
    """
    reponse = requete_noeud(operation, "DELETE", NOEUDS[index], f"/morceau/{nom_morceau(id_fichier, index)}")
    return reponse is not None and reponse.status_code in (200, 404)


def supprimer_fichier(operation, meta):
    """
    D'abord les métadonnées, puis les morceaux. Dans cet ordre, un arrêt
    en cours de route ne laisse que des morceaux orphelins, invisibles et
    sans danger ; l'ordre inverse laisserait un fichier listé mais
    incomplet. Les nœuds injoignables gardent leur morceau : on les signale.
    """
    metadonnees.supprimer(meta["id"])
    if os.path.exists(chemin_reference(meta["id"])):
        os.remove(chemin_reference(meta["id"]))
    shutil.rmtree(os.path.dirname(chemin_version(meta["id"], "fichier")), ignore_errors=True)

    supprimes = en_parallele(lambda index: supprimer_morceau(operation, meta["id"], index), range(N))
    restes = [NOEUDS[i] for i in range(N) if not supprimes[i]]
    journal(f"'{meta['nom']}' [{meta['id']}] supprimé"
            + (f", morceaux restés sur {', '.join(restes)} (injoignables)" if restes else ""))
    return {"id": meta["id"], "nom": meta["nom"], "morceaux_supprimes": N - len(restes),
            "noeuds_injoignables": restes}


@app.delete("/fichier/<id_fichier>")
def supprimer_un_fichier(id_fichier):
    meta = metadonnees.lire(id_fichier)
    if meta is None:
        return reponse_erreur(f"Fichier inconnu : {id_fichier}", 404)
    operation = journal_requetes.nouvelle_operation(f"Suppression de '{meta['nom']}'")
    rapport = supprimer_fichier(operation, meta)
    journal_requetes.terminer_operation(operation, True, f"{rapport['morceaux_supprimes']}/{N} morceaux supprimés")
    return jsonify(rapport)


@app.delete("/fichiers")
def supprimer_tous_les_fichiers():
    metas = metadonnees.lister()
    operation = journal_requetes.nouvelle_operation(f"Suppression de tous les fichiers ({len(metas)})")
    rapports = [supprimer_fichier(operation, meta) for meta in metas]
    journal_requetes.terminer_operation(operation, True, f"{len(rapports)} fichier(s) supprimé(s)")
    return jsonify({"nb_supprimes": len(rapports), "fichiers": rapports})


# ----------------------------------------------------------------------
# État des nœuds et pannes
# ----------------------------------------------------------------------
def etat_du_noeud(index, metas):
    """Vivant ou non, et quel morceau de quel fichier ce nœud doit porter."""
    noeud = NOEUDS[index]
    vivant = noeud_est_vivant(noeud)
    presents = morceaux_du_noeud(noeud) if vivant else None
    morceaux = [{"id": meta["id"], "fichier": meta["nom"],
                 "morceau": meta["morceaux"][index]["nom"],
                 # None = on ne peut pas savoir (nœud injoignable)
                 "present": None if presents is None else nom_morceau(meta["id"], index) in presents}
                for meta in metas]
    return {"nom": noeud, "numero": index + 1, "role": role_du_noeud(index),
            "conteneur": pilote_docker.etat_conteneur(noeud),
            "vivant": vivant, "morceaux": morceaux}


@app.get("/etat")
def etat():
    metas = metadonnees.lister()
    noeuds = en_parallele(lambda index: etat_du_noeud(index, metas), range(N))
    vivants = [i for i, noeud in enumerate(noeuds) if noeud["vivant"]]
    # Pour LRC, savoir si on peut relire dépend de QUELS nœuds sont tombés,
    # pas seulement de combien : on pose la question au code lui-même.
    lisible = {nom: codage.est_recuperable(vivants) for nom, codage in CODAGES.items()}
    return jsonify({"k": K, "n": N, "nb_vivants": len(vivants),
                    "algorithmes": {nom: c.nom_complet() for nom, c in CODAGES.items()},
                    "tolerance": {nom: c.tolerance() for nom, c in CODAGES.items()},
                    "lisible": lisible,
                    "docker_disponible": pilote_docker.docker_disponible(),
                    "noeuds": noeuds})


# action demandée dans l'URL -> (fonction de pilote_docker, titre pour le journal)
ACTIONS_NOEUD = {
    "panne": (pilote_docker.arreter, "Mise en panne de {} (docker stop)"),
    "relancer": (pilote_docker.demarrer, "Relance de {} (docker start)"),
    "vider": (pilote_docker.vider_disque, "Disque de {} vidé (perte des morceaux)"),
}


@app.post("/noeud/<int:numero>/<action>")
def agir_sur_noeud(numero, action):
    if not 1 <= numero <= N or action not in ACTIONS_NOEUD:
        return reponse_erreur(f"Action inconnue : {action} sur le nœud {numero}", 404)
    nom = NOEUDS[numero - 1]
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


# ----------------------------------------------------------------------
# Réparation
# ----------------------------------------------------------------------
def groupes_a_reparer(codage, candidats, absents):
    """
    D'abord tous les absents ensemble (un seul plan de lecture). Si c'est
    impossible, un par un : avec LRC, un groupe peut rester réparable par
    XOR local même quand le fichier entier ne l'est plus.
    """
    try:
        codage.plan_lecture(candidats, absents)
        return [absents]
    except ErreurDecodage:
        return [[index] for index in absents]


def reparer_fichier(operation, meta, contenus_noeuds):
    """
    Reconstruit les morceaux de ce fichier absents des nœuds vivants.
    contenus_noeuds[i] : noms des morceaux du nœud i (None s'il est mort).
    """
    codage = codage_du_fichier(meta)
    morts = {i for i, contenu in enumerate(contenus_noeuds) if contenu is None}
    absents = [i for i, contenu in enumerate(contenus_noeuds)
               if contenu is not None and nom_morceau(meta["id"], i) not in contenu]
    rapport = {"nom": meta["nom"], "algo": meta["algorithme"], "repares": [], "irreparables": []}
    if not absents:
        return rapport

    lus, exclus, repares = {}, morts | set(absents), []
    candidats = [i for i in range(N) if i not in exclus]
    debut = time.perf_counter()
    for voulus in groupes_a_reparer(codage, candidats, absents):
        try:
            lire_selon_plan(operation, meta, codage, voulus, lus, exclus)
        except ErreurDecodage:
            rapport["irreparables"] += [codage.nom_morceau(i) for i in voulus]
            continue
        reconstruits, _nb = codage.reconstruire(lus, voulus)
        for index in voulus:
            if renvoyer_morceau(operation, meta, index, reconstruits[index]):
                repares.append(index)
            else:
                rapport["irreparables"].append(codage.nom_morceau(index))
    temps_decodage = millisecondes_depuis(debut)

    rapport["repares"] = [NOEUDS[i] for i in repares]
    metadonnees.confirmer(meta, repares)
    metadonnees.ecrire(meta)
    metriques.enregistrer("reparation", meta["algorithme"], meta["nom"], not rapport["irreparables"],
                          taille=meta["taille"], temps_decodage_ms=temps_decodage,
                          morceaux_lus=len(lus),
                          octets_transferes=octets(lus.values()) + meta["taille_morceau"] * len(repares),
                          nb_pannes=len(morts) + len(absents), morceaux_repares=len(repares))
    return rapport


def renvoyer_morceau(operation, meta, index, contenu):
    """Vérifie le morceau reconstruit (hash) puis le renvoie sur son nœud. Renvoie True si c'est fait."""
    if metadonnees.sha256(contenu) != meta["morceaux"][index]["sha256"]:
        return False
    if not envoyer_morceau(operation, NOEUDS[index], nom_morceau(meta["id"], index), contenu):
        return False
    journal(f"'{meta['nom']}' : {meta['morceaux'][index]['nom']} reconstruit sur {NOEUDS[index]}")
    return True


@app.post("/reparer")
def reparer():
    operation = journal_requetes.nouvelle_operation("Réparation de tous les fichiers")
    # Une seule requête /liste par nœud pour savoir ce qui manque, au lieu
    # de télécharger tous les morceaux de tous les fichiers.
    contenus_noeuds = en_parallele(morceaux_du_noeud, NOEUDS)
    rapports = {meta["id"]: reparer_fichier(operation, meta, contenus_noeuds)
                for meta in metadonnees.lister()}
    nb_repares = sum(len(r["repares"]) for r in rapports.values())
    nb_incomplets = sum(1 for r in rapports.values() if r["irreparables"])

    bilan = f"{nb_repares} morceau(x) reconstruit(s)"
    if nb_incomplets:
        bilan += f", {nb_incomplets} fichier(s) pas entièrement réparable(s) pour l'instant"
    journal_requetes.terminer_operation(operation, nb_incomplets == 0, bilan)
    journal(f"Réparation terminée : {bilan}")
    return jsonify({"morceaux_repares": nb_repares, "fichiers": rapports})


# ----------------------------------------------------------------------
# Métriques
# ----------------------------------------------------------------------
def theorique():
    """Propriétés exactes de chaque code (calculées une seule fois au premier appel)."""
    if not _cache_theorique:
        for nom, codage in CODAGES.items():
            _cache_theorique[nom] = {"nom_complet": codage.nom_complet(),
                                     "tolerance": codage.tolerance(),
                                     **proprietes_theoriques(codage)}
    return _cache_theorique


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
# Pages web et journal
# ----------------------------------------------------------------------
@app.get("/")
def page_interface():
    return send_file(PAGE_INTERFACE)


@app.get("/comparaison")
def page_comparaison():
    return send_file(PAGE_COMPARAISON)


@app.get("/journal")
def lire_journal():
    apres = request.args.get("apres", default=0, type=int)
    return jsonify(journal_requetes.entrees_apres(apres))


if __name__ == "__main__":
    journal(f"démarrage : {', '.join(c.nom_complet() for c in CODAGES.values())}, "
            f"nœuds = {', '.join(NOEUDS)}")
    journal("interface web : http://localhost:8000/  -  comparaison : /comparaison")
    app.run(host="0.0.0.0", port=8000, threaded=True)
