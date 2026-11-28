"""
Tests du module central/metriques.py (sans lancer Flask ni Docker).

Lancer depuis la racine du projet :  python -m unittest discover -s tests -v
"""

import os
import sys
import tempfile
import unittest

# metriques.py est dans central/ ; on l'ajoute EN FIN de chemin pour ne pas
# masquer le central.py de la racine (prototype local, testé ailleurs).
sys.path.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "central"))

import metriques  # noqa: E402

from codage import fabrique_codage, proprietes_theoriques  # noqa: E402


class TestEnregistrement(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        self.chemin = os.path.join(self.dossier.name, "metriques.json")

    def tearDown(self):
        self.dossier.cleanup()

    def test_enregistrer_puis_charger(self):
        self.assertEqual(metriques.charger(self.chemin), [])
        metriques.enregistrer("ecriture", "rs", "a.txt", True, chemin=self.chemin,
                              taille=100, temps_encodage_ms=3.5, octets_transferes=170)
        metriques.enregistrer("lecture", "lrc", "b.txt", False, chemin=self.chemin, nb_pannes=5)
        entrees = metriques.charger(self.chemin)
        self.assertEqual(len(entrees), 2)
        self.assertEqual(entrees[0]["temps_encodage_ms"], 3.5)
        self.assertIsNone(entrees[0]["temps_decodage_ms"])    # champ absent -> None
        self.assertFalse(entrees[1]["succes"])

    def test_operation_inconnue(self):
        with self.assertRaises(ValueError):
            metriques.enregistrer("suppression", "rs", "a", True, chemin=self.chemin)

    def test_effacer(self):
        metriques.enregistrer("lecture", "rs", "a", True, chemin=self.chemin)
        metriques.effacer(self.chemin)
        self.assertEqual(metriques.charger(self.chemin), [])


def entree(operation, algo, succes=True, **mesures):
    base = {champ: None for champ in metriques.CHAMPS_NUMERIQUES}
    base.update(operation=operation, algo=algo, fichier="f", succes=succes, **mesures)
    return base


class TestResume(unittest.TestCase):
    def test_resume_par_algorithme(self):
        entrees = [
            entree("reparation", "rs", morceaux_lus=6, octets_transferes=700, morceaux_repares=1),
            entree("reparation", "lrc", morceaux_lus=3, octets_transferes=400, morceaux_repares=1),
            # Réparation de 2 morceaux : exclue de la moyenne "1 panne".
            entree("reparation", "lrc", morceaux_lus=6, octets_transferes=800, morceaux_repares=2),
            entree("lecture", "lrc", nb_pannes=0, morceaux_lus=6),
            entree("lecture", "lrc", nb_pannes=4, morceaux_lus=6),
            entree("lecture", "lrc", succes=False, nb_pannes=4, morceaux_lus=0),
        ]
        resume = metriques.resumer(entrees, ("rs", "lrc"))
        self.assertEqual(resume["rs"]["lectures_reparation_1_panne"], 6)
        self.assertEqual(resume["lrc"]["lectures_reparation_1_panne"], 3)
        self.assertEqual(resume["lrc"]["octets_reparation_1_panne"], 400)
        self.assertEqual(resume["lrc"]["lecture"]["nb"], 3)
        self.assertAlmostEqual(resume["lrc"]["lecture"]["taux_succes"], 2 / 3)
        self.assertEqual(resume["lrc"]["survie_par_nb_pannes"][4],
                         {"essais": 2, "succes": 1, "taux": 0.5})
        # Aucune mesure : None plutôt qu'une division par zéro.
        self.assertIsNone(resume["rs"]["ecriture"]["temps_encodage_ms_moyen"])


class TestProprietesTheoriques(unittest.TestCase):
    def test_valeurs_connues(self):
        rs = proprietes_theoriques(fabrique_codage("rs"))
        lrc = proprietes_theoriques(fabrique_codage("lrc"))
        self.assertEqual((rs["tolerance_garantie"], lrc["tolerance_garantie"]), (4, 3))
        self.assertEqual(rs["lectures_reparation_1_panne"], 6)
        # 8 morceaux à 3 lectures (groupes) + Q1, Q2 à 6 lectures : 36 / 10.
        self.assertAlmostEqual(lrc["lectures_reparation_1_panne"], 3.6)
        self.assertAlmostEqual(lrc["taux_recuperation"][4], 180 / 210)


if __name__ == "__main__":
    unittest.main(verbosity=2)
