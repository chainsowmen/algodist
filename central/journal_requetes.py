"""
Journal des requêtes HTTP envoyées par le central aux nœuds.

Chaque action de l'utilisateur (écrire, lire, réparer, mettre en panne...)
ouvre une "opération". Toutes les requêtes faites pour cette action y
sont rattachées, puis l'opération se termine par un bilan.

Le journal est une suite d'entrées numérotées 1, 2, 3... L'interface web
demande régulièrement "les entrées après la n°X" pour afficher en direct
ce qui circule sur le réseau.

Trois sortes d'entrées :
    {"sorte": "operation", "operation": 7, "titre": "Écriture de photo.jpg"}
    {"sorte": "requete",   "operation": 7, "methode": "PUT", "noeud": "noeud3", ...}
    {"sorte": "fin",       "operation": 7, "succes": True, "bilan": "..."}
"""

import itertools
import threading
import time
from collections import deque

NB_ENTREES_GARDEES = 2000      # les plus anciennes sont oubliées

_verrou = threading.Lock()     # plusieurs threads écrivent en même temps
_numeros_entree = itertools.count(1)
_numeros_operation = itertools.count(1)
_entrees = deque(maxlen=NB_ENTREES_GARDEES)


def _heure():
    return time.strftime("%H:%M:%S")


def _ajouter(entree):
    with _verrou:
        entree["id"] = next(_numeros_entree)
        entree["heure"] = _heure()
        _entrees.append(entree)


def nouvelle_operation(titre):
    """Ouvre une opération et renvoie son numéro."""
    numero = next(_numeros_operation)
    _ajouter({"sorte": "operation", "operation": numero, "titre": titre})
    return numero


def ajouter_requete(operation, methode, noeud, chemin, resultat, octets, duree):
    """
    Enregistre une requête vers un nœud.
    resultat : code HTTP (200, 201, 404...) ou "ne répond pas".
    octets   : octets envoyés (PUT) ou reçus (GET).
    """
    _ajouter({"sorte": "requete", "operation": operation, "methode": methode,
              "noeud": noeud, "chemin": chemin, "resultat": resultat,
              "octets": octets, "duree_ms": round(duree * 1000)})


def terminer_operation(operation, succes, bilan):
    _ajouter({"sorte": "fin", "operation": operation, "succes": succes, "bilan": bilan})


def entrees_apres(numero):
    """Toutes les entrées dont le numéro est strictement supérieur à numero."""
    with _verrou:
        return [entree for entree in _entrees if entree["id"] > numero]
