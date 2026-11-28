"""
Le nœud de stockage (noeud/noeud.py) : PUT, GET, DELETE d'un morceau.

Lancer depuis la racine du projet :  python -m pytest tests -q
"""

import importlib.util
import os

import pytest

from conftest import RACINE


@pytest.fixture
def client(tmp_path, monkeypatch):
    # noeud/noeud.py porte le même nom que noeud.py (prototype) à la racine.
    spec = importlib.util.spec_from_file_location("noeud_docker", os.path.join(RACINE, "noeud", "noeud.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "DOSSIER_DONNEES", str(tmp_path))
    return module.app.test_client()


def test_stocker_lire_supprimer(client):
    assert client.put("/morceau/abc.morceau0", data=b"octets").status_code == 201
    assert client.get("/morceau/abc.morceau0").data == b"octets"
    assert client.delete("/morceau/abc.morceau0").status_code == 200
    assert client.get("/morceau/abc.morceau0").status_code == 404
    assert client.delete("/morceau/abc.morceau0").status_code == 404
    assert client.get("/liste").json["morceaux"] == []


def test_nom_dangereux_refuse(client):
    assert client.delete("/morceau/..").status_code == 400
