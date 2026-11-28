"""
Partie 5 : routes du central (état, pannes, réparation, métriques), avec
des nœuds simulés (voir conftest.py).

Lancer depuis la racine du projet :  python -m pytest tests -q
"""

import pytest


def test_etat_indique_le_morceau_de_chaque_noeud(central):
    id_fichier = central.envoyer(b"x" * 100, "a.txt", "lrc").json["id"]
    central.reseau.tuer(10)
    etat = central.client.get("/etat").json

    assert etat["nb_vivants"] == 9
    assert etat["tolerance"] == {"rs": 4, "lrc": 3}
    noeud1, noeud9, noeud10 = etat["noeuds"][0], etat["noeuds"][8], etat["noeuds"][9]
    assert noeud1["vivant"] and not noeud10["vivant"]
    assert noeud1["morceaux"] == [{"id": id_fichier, "fichier": "a.txt", "morceau": "D1", "present": True}]
    assert noeud9["morceaux"][0]["morceau"] == "Q1"
    assert noeud10["morceaux"][0]["present"] is None            # injoignable : on ne sait pas


def test_panne_et_relance_passent_par_docker(central, monkeypatch):
    appels = []
    monkeypatch.setitem(central.module.ACTIONS_NOEUD, "panne",
                        (lambda nom: appels.append(("stop", nom)), "Panne de {}"))
    monkeypatch.setitem(central.module.ACTIONS_NOEUD, "relancer",
                        (lambda nom: appels.append(("start", nom)), "Relance de {}"))
    assert central.client.post("/noeud/3/panne").status_code == 200
    assert central.client.post("/noeud/3/relancer").status_code == 200
    assert appels == [("stop", "noeud3"), ("start", "noeud3")]
    assert central.client.post("/noeud/11/panne").status_code == 404
    assert central.client.post("/noeud/3/exploser").status_code == 404


def disque_vide(central, numero, id_fichier):
    """Simule un disque remplacé : le morceau de ce fichier disparaît du nœud."""
    del central.reseau.disques[f"noeud{numero}"][f"{id_fichier}.morceau{numero - 1}"]


@pytest.mark.parametrize("algo, lectures_attendues", [("rs", 6), ("lrc", 3)])
def test_reparer_une_panne_lrc_ne_lit_que_le_groupe(central, algo, lectures_attendues):
    contenu = b"abcdef" * 200
    id_fichier = central.envoyer(contenu, "f.bin", algo).json["id"]
    disque_vide(central, 2, id_fichier)                         # D2 perdu
    central.reseau.requetes.clear()

    rapport = central.client.post("/reparer").json
    assert rapport["morceaux_repares"] == 1
    assert rapport["fichiers"][id_fichier]["repares"] == ["noeud2"]
    lectures = [r for r in central.reseau.requetes if r[0] == "GET" and r[2].startswith("/morceau/")]
    assert len(lectures) == lectures_attendues
    if algo == "lrc":
        assert sorted(n for _m, n, _c in lectures) == ["noeud1", "noeud3", "noeud7"]   # D1, D3, P1

    stocke = central.reseau.disques["noeud2"][f"{id_fichier}.morceau1"]
    assert stocke == contenu[200:400]                           # code systématique : D2 brut


def test_reparation_rend_le_fichier_complet(central):
    central.reseau.tuer(5)
    id_fichier = central.envoyer(b"q" * 300, "q.bin", "rs").json["id"]
    assert central.client.get(f"/metadonnees/{id_fichier}").json["complet"] is False
    central.reseau.relancer_tous()
    central.client.post("/reparer")
    assert central.client.get(f"/metadonnees/{id_fichier}").json["complet"] is True


def test_reparation_locale_au_dela_de_la_tolerance(central):
    """LRC, 5 morceaux absents : le fichier n'est plus décodable, mais D4 se répare par XOR."""
    id_fichier = central.envoyer(b"w" * 600, "w.bin", "lrc").json["id"]
    for numero in (1, 2, 4, 9, 10):
        disque_vide(central, numero, id_fichier)
    rapport = central.client.post("/reparer").json["fichiers"][id_fichier]
    assert rapport["repares"] == ["noeud4"]
    assert sorted(rapport["irreparables"]) == ["D1", "D2", "Q1", "Q2"]


def test_metriques_enregistrent_statut_et_pourcentage(central):
    id_fichier = central.envoyer(b"m" * 600, "m.bin", "rs").json["id"]
    central.client.get(f"/fichier/{id_fichier}")
    central.reseau.tuer(1, 2, 3, 7, 8)
    central.client.get(f"/fichier/{id_fichier}")

    entrees = central.module.metriques.charger()
    ecriture, intacte, degradee = entrees
    assert ecriture["operation"] == "ecriture" and ecriture["temps_encodage_ms"] is not None
    assert (intacte["statut"], intacte["pourcentage_recupere"], intacte["morceaux_lus"]) == ("intact", 100.0, 6)
    assert degradee["statut"] == "degrade"
    assert degradee["pourcentage_recupere"] == 50.0             # D4, D5, D6 survivent
    assert degradee["nb_pannes"] == 5
    for champ in ("algo", "taille", "temps_decodage_ms", "octets_transferes"):
        assert degradee[champ] is not None

    resume = central.client.get("/metriques").json
    assert resume["mesure"]["rs"]["pourcentage_moyen_degrade"] == 50.0
    assert resume["theorique"]["lrc"]["tolerance"] == 3
    assert resume["theorique"]["rs"]["pourcentage_recupere"]["5"] == 0.5


def test_pages_web(central):
    assert central.client.get("/").status_code == 200
    assert central.client.get("/comparaison").status_code == 200
