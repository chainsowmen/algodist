"""
Outils communs aux tests pytest : un central Flask relié à 10 nœuds
SIMULÉS en mémoire (pas de Docker, pas de réseau).

Le central ne parle aux nœuds qu'à travers le module requests : on le
remplace par FauxReseau, qui range les morceaux dans des dictionnaires et
qui peut "tuer" un nœud (il lève alors une erreur de connexion, comme un
vrai conteneur arrêté).
"""

import importlib.util
import io
import os
import sys
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest
import requests

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOSSIER_CENTRAL = os.path.join(RACINE, "central")
# metadonnees.py, metriques.py... sont dans central/. On ajoute ce dossier
# EN FIN de chemin pour ne pas masquer le central.py de la racine
# (le prototype local, testé dans test_reed_solomon.py).
if DOSSIER_CENTRAL not in sys.path:
    sys.path.append(DOSSIER_CENTRAL)

_module_central = None


def charger_central():
    """central/central.py, chargé sous le nom "central_docker" (même raison)."""
    global _module_central
    if _module_central is None:
        spec = importlib.util.spec_from_file_location(
            "central_docker", os.path.join(DOSSIER_CENTRAL, "central.py"))
        _module_central = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_module_central)
    return _module_central


class FausseReponse:
    def __init__(self, code, contenu=b"", json_=None):
        self.status_code = code
        self.content = contenu
        self._json = json_

    def json(self):
        return self._json


class FauxReseau:
    """Se fait passer pour le module requests, vu depuis le central."""

    RequestException = requests.RequestException

    def __init__(self, noeuds):
        self.disques = {noeud: {} for noeud in noeuds}
        self.morts = set()
        self.requetes = []                # (méthode, nœud, chemin), dans l'ordre
        self.avant_chaque_envoi = None    # fonction appelée avant chaque PUT

    def request(self, methode, url, data=None, timeout=None):
        adresse = urlparse(url)
        noeud, chemin = adresse.hostname, adresse.path
        if noeud in self.morts:
            raise requests.ConnectionError(f"{noeud} est arrêté")
        self.requetes.append((methode, noeud, chemin))
        disque = self.disques[noeud]

        if chemin == "/sante":
            return FausseReponse(200, json_={"etat": "vivant"})
        if chemin == "/liste":
            return FausseReponse(200, json_={"morceaux": sorted(disque)})
        nom = chemin[len("/morceau/"):]
        if methode == "PUT":
            if self.avant_chaque_envoi:
                self.avant_chaque_envoi(noeud, nom)
            disque[nom] = bytes(data)
            return FausseReponse(201)
        if methode == "DELETE":
            return FausseReponse(200 if disque.pop(nom, None) is not None else 404)
        if nom in disque:
            return FausseReponse(200, disque[nom])
        return FausseReponse(404)

    def get(self, url, timeout=None):
        return self.request("GET", url, timeout=timeout)

    # Raccourcis pour les tests
    def tuer(self, *numeros):
        self.morts.update(f"noeud{n}" for n in numeros)

    def relancer_tous(self):
        self.morts.clear()


@pytest.fixture
def central(tmp_path, monkeypatch):
    """Le central, ses nœuds simulés et un dossier /meta temporaire."""
    module = charger_central()
    reseau = FauxReseau(module.NOEUDS)
    monkeypatch.setattr(module, "requests", reseau)
    monkeypatch.setattr(module.metadonnees, "DOSSIER_META", str(tmp_path))
    monkeypatch.setattr(module.metriques, "FICHIER_METRIQUES", str(tmp_path / "metriques.json"))
    # Pas de Docker pendant les tests.
    monkeypatch.setattr(module.pilote_docker, "etat_conteneur", lambda nom: "inconnu")
    monkeypatch.setattr(module.pilote_docker, "docker_disponible", lambda: False)

    def envoyer(contenu, nom="essai.bin", algo="rs"):
        """POST /fichier en formulaire, comme le site. Renvoie le JSON de réponse."""
        reponse = module.app.test_client().post(
            f"/fichier?algo={algo}", data={"fichier": (io.BytesIO(contenu), nom)},
            content_type="multipart/form-data")
        return reponse

    return SimpleNamespace(module=module, reseau=reseau, client=module.app.test_client(),
                           dossier=tmp_path, envoyer=envoyer)


def image_test(largeur=40, hauteur=30, mode="RGB"):
    """Une petite image PNG avec un dégradé : chaque ligne est différente."""
    from PIL import Image

    image = Image.new(mode, (largeur, hauteur))
    for y in range(hauteur):
        for x in range(largeur):
            valeur = (x * 6 + y * 8) % 256
            image.putpixel((x, y), valeur if mode == "L" else (valeur, 255 - valeur, (x * y) % 256))
    sortie = io.BytesIO()
    image.save(sortie, format="PNG")
    return sortie.getvalue(), image
