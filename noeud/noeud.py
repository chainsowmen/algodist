"""
Nœud de stockage (un conteneur Docker par nœud).

Le nœud est volontairement "bête" : il ne connaît rien à Reed-Solomon.
Il range des morceaux (des suites d'octets) dans son dossier /data et
les rend quand on les lui demande. Toute l'intelligence est dans le
central.

Routes HTTP :
    PUT /morceau/<nom>   stocke le corps de la requête sous ce nom
    GET /morceau/<nom>   renvoie le morceau (404 s'il est absent)
    DELETE /morceau/<nom>  supprime le morceau (404 s'il est absent)
    GET /sante           répond si le nœud est en vie
    GET /liste           liste les morceaux présents
"""

import os
import re

from flask import Flask, abort, jsonify, request

DOSSIER_DONNEES = os.environ.get("DOSSIER_DONNEES", "/data")
NOM_NOEUD = os.environ.get("NOM_NOEUD", "noeud")
PORT = 5000

# Un nom de morceau ne contient que des caractères "sûrs" : cela empêche
# d'écrire en dehors de /data avec un nom du genre "../../etc/passwd".
FORMAT_NOM_VALIDE = re.compile(r"^[A-Za-z0-9._-]+$")

app = Flask(__name__)


def journal(message):
    print(f"[{NOM_NOEUD}] {message}", flush=True)


def chemin_morceau(nom):
    """Renvoie le chemin du fichier qui contient le morceau, ou 400 si le nom est invalide."""
    if not FORMAT_NOM_VALIDE.match(nom) or nom in (".", ".."):
        abort(400, description=f"Nom de morceau invalide : {nom}")
    return os.path.join(DOSSIER_DONNEES, nom)


@app.put("/morceau/<nom>")
def stocker_morceau(nom):
    chemin = chemin_morceau(nom)
    contenu = request.get_data()
    with open(chemin, "wb") as fichier:
        fichier.write(contenu)
    journal(f"morceau '{nom}' stocké ({len(contenu)} octets)")
    return jsonify({"noeud": NOM_NOEUD, "morceau": nom, "taille": len(contenu)}), 201


@app.get("/morceau/<nom>")
def lire_morceau(nom):
    chemin = chemin_morceau(nom)
    if not os.path.exists(chemin):
        abort(404, description=f"Morceau '{nom}' absent de {NOM_NOEUD}")
    with open(chemin, "rb") as fichier:
        contenu = fichier.read()
    return contenu, 200, {"Content-Type": "application/octet-stream"}


@app.delete("/morceau/<nom>")
def supprimer_morceau(nom):
    """Supprime le morceau ; 404 s'il n'existe pas (le central considère alors que c'est fait)."""
    chemin = chemin_morceau(nom)
    if not os.path.exists(chemin):
        abort(404, description=f"Morceau '{nom}' absent de {NOM_NOEUD}")
    os.remove(chemin)
    journal(f"morceau '{nom}' supprimé")
    return jsonify({"noeud": NOM_NOEUD, "morceau": nom, "supprime": True})


@app.get("/sante")
def sante():
    return jsonify({"noeud": NOM_NOEUD, "etat": "vivant"})


@app.get("/liste")
def lister_morceaux():
    noms = sorted(os.listdir(DOSSIER_DONNEES))
    return jsonify({"noeud": NOM_NOEUD, "morceaux": noms})


if __name__ == "__main__":
    os.makedirs(DOSSIER_DONNEES, exist_ok=True)
    journal(f"démarrage, stockage dans {DOSSIER_DONNEES}")
    app.run(host="0.0.0.0", port=PORT)
