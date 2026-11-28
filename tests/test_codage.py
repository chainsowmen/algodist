"""
Tests de l'interface commune (codage.py) : les MÊMES tests tournent sur
Reed-Solomon et sur LRC, ce qui garantit que le central peut utiliser
l'un ou l'autre sans rien changer.

Lancer depuis la racine du projet :  python -m pytest
"""

import hashlib
import itertools
import random
import unittest

from codage import ALGORITHMES, Codage, ErreurDecodage, fabrique_codage
from lrc import LRC
from matrice import extraire_lignes, rang_matrice
from reed_solomon import ReedSolomon

# Nombre de pannes que chaque code tolère QUELLES QUE SOIENT les pannes.
TOLERANCE_GARANTIE = {"rs": 4, "lrc": 3}


def donnees_aleatoires(k, taille, graine):
    generateur = random.Random(graine)
    return [bytes(generateur.randrange(256) for _ in range(taille)) for _ in range(k)]


def empreinte(morceaux):
    """SHA-256 du contenu complet : c'est ce que le central compare à la lecture."""
    return hashlib.sha256(b"".join(morceaux)).hexdigest()


class TestFabrique(unittest.TestCase):
    def test_types_et_noms(self):
        self.assertIsInstance(fabrique_codage("rs"), ReedSolomon)
        self.assertIsInstance(fabrique_codage("lrc"), LRC)
        for nom in ALGORITHMES:
            codage = fabrique_codage(nom)
            self.assertIsInstance(codage, Codage)
            self.assertEqual(codage.nom, nom)
            self.assertEqual(codage.n, 10)      # un morceau par nœud
            self.assertEqual(codage.k, 6)

    def test_algorithme_inconnu(self):
        with self.assertRaises(ValueError):
            fabrique_codage("raid5")

    def test_surcout(self):
        # Même place disque pour les deux : 10 morceaux pour 6 de données.
        for nom in ALGORITHMES:
            self.assertAlmostEqual(fabrique_codage(nom).surcout(), 10 / 6)

    def test_tolerance_et_parametres(self):
        rs, lrc = fabrique_codage("rs"), fabrique_codage("lrc")
        self.assertEqual(rs.tolerance(), 4)
        self.assertEqual(lrc.tolerance(), 3)
        self.assertEqual(rs.parametres(), {"k": 6, "m": 4})
        self.assertEqual(lrc.parametres(), {"k": 6, "l": 2, "r": 2})
        for nom in ALGORITHMES:
            self.assertEqual(fabrique_codage(nom).tolerance(), TOLERANCE_GARANTIE[nom])

    def test_codes_systematiques(self):
        """Les k premières lignes de la matrice génératrice sont l'identité."""
        for nom in ALGORITHMES:
            codage = fabrique_codage(nom)
            for i in range(codage.k):
                attendu = [1 if j == i else 0 for j in range(codage.k)]
                self.assertEqual(codage.matrice_generatrice[i], attendu)


class TestToutesLesPannes(unittest.TestCase):
    """Encode puis décode avec TOUTES les combinaisons de pannes, vérification par hash."""

    def verifier_algorithme(self, nom):
        codage = fabrique_codage(nom)
        donnees = donnees_aleatoires(codage.k, 24, graine=len(nom))
        hash_origine = empreinte(donnees)
        morceaux = codage.encoder(donnees)
        self.assertEqual(len(morceaux), codage.n)
        self.assertEqual(morceaux[:codage.k], donnees)        # code systématique

        for nb_pannes in range(codage.n + 1):
            for pannes in itertools.combinations(range(codage.n), nb_pannes):
                disponibles = {i: morceaux[i] for i in range(codage.n) if i not in pannes}
                recuperable = codage.est_recuperable(disponibles)
                if nb_pannes <= TOLERANCE_GARANTIE[nom]:
                    self.assertTrue(recuperable, f"{nom} : pannes {pannes}")
                with self.subTest(algo=nom, pannes=pannes):
                    if recuperable:
                        donnees_lues, nb_lus = codage.decoder(disponibles)
                        self.assertEqual(empreinte(donnees_lues), hash_origine)
                        self.assertEqual(nb_lus, codage.k)
                    else:
                        with self.assertRaises(ErreurDecodage):
                            codage.decoder(disponibles)

    def test_reed_solomon(self):
        self.verifier_algorithme("rs")

    def test_lrc(self):
        self.verifier_algorithme("lrc")


class TestReparation(unittest.TestCase):
    def test_chaque_morceau_reconstruit_a_l_identique(self):
        for nom in ALGORITHMES:
            codage = fabrique_codage(nom)
            morceaux = codage.encoder(donnees_aleatoires(codage.k, 16, graine=7))
            for perdu in range(codage.n):
                disponibles = {i: morceaux[i] for i in range(codage.n) if i != perdu}
                with self.subTest(algo=nom, perdu=perdu):
                    morceau, _nb_lus = codage.reconstruire_morceau(disponibles, perdu)
                    self.assertEqual(morceau, morceaux[perdu])

    def test_lectures_pour_une_panne(self):
        """Le cœur de la comparaison : RS lit toujours 6 morceaux, LRC 3 dans un groupe."""
        rs, lrc = fabrique_codage("rs"), fabrique_codage("lrc")
        for perdu in range(10):
            survivants = [i for i in range(10) if i != perdu]
            self.assertEqual(len(rs.plan_lecture(survivants, [perdu])), 6)
            attendu = 6 if perdu in (8, 9) else 3     # Q1, Q2 dépendent de toutes les données
            self.assertEqual(len(lrc.plan_lecture(survivants, [perdu])), attendu)

    def test_plan_coherent_avec_reconstruire(self):
        """Ne fournir QUE les morceaux du plan doit suffire (c'est ce que fait le central)."""
        for nom in ALGORITHMES:
            codage = fabrique_codage(nom)
            morceaux = codage.encoder(donnees_aleatoires(codage.k, 8, graine=9))
            for pannes in itertools.combinations(range(codage.n), 2):
                survivants = [i for i in range(codage.n) if i not in pannes]
                plan = codage.plan_lecture(survivants, pannes)
                lus = {i: morceaux[i] for i in plan}
                reconstruits, nb_lus = codage.reconstruire(lus, pannes)
                self.assertEqual(nb_lus, len(plan))
                for index in pannes:
                    self.assertEqual(reconstruits[index], morceaux[index])

    def test_lecture_sans_panne_ne_lit_que_les_donnees(self):
        for nom in ALGORITHMES:
            codage = fabrique_codage(nom)
            self.assertEqual(codage.plan_lecture(range(codage.n), range(codage.k)),
                             list(range(codage.k)))


class TestDecodagePartiel(unittest.TestCase):
    """decoder_partiel() doit trouver EXACTEMENT les données récupérables, avec les bons octets."""

    @staticmethod
    def recuperable_par_le_rang(codage, disponibles, j):
        """
        Vérification indépendante : D_j est récupérable si ajouter l'équation
        "D_j = ?" (le vecteur e_j) n'augmente pas le rang des lignes disponibles.
        """
        lignes = extraire_lignes(codage.matrice_generatrice, sorted(disponibles))
        e_j = [1 if c == j else 0 for c in range(codage.k)]
        return rang_matrice(lignes + [e_j]) == rang_matrice(lignes)

    def test_toutes_les_pannes(self):
        for nom in ALGORITHMES:
            codage = fabrique_codage(nom)
            donnees = donnees_aleatoires(codage.k, 8, graine=11)
            morceaux = codage.encoder(donnees)
            for nb_pannes in range(codage.n + 1):
                for pannes in itertools.combinations(range(codage.n), nb_pannes):
                    disponibles = {i: morceaux[i] for i in range(codage.n) if i not in pannes}
                    retrouves = codage.decoder_partiel(disponibles)
                    attendus = {j for j in range(codage.k)
                                if disponibles and self.recuperable_par_le_rang(codage, disponibles, j)}
                    with self.subTest(algo=nom, pannes=pannes):
                        self.assertEqual(set(retrouves), attendus)
                        self.assertEqual(sorted(retrouves), codage.donnees_recuperables(disponibles))
                        for j, contenu in retrouves.items():
                            self.assertEqual(contenu, donnees[j])

    def test_lrc_repare_un_groupe_meme_au_dela_de_la_tolerance(self):
        """5 pannes : D1, D2, Q1, Q2 et D4. Le groupe 2 se répare par XOR (D4 = D5^D6^P2)."""
        lrc = fabrique_codage("lrc")
        donnees = donnees_aleatoires(6, 10, graine=12)
        morceaux = lrc.encoder(donnees)
        pannes = {0, 1, 8, 9, 3}
        disponibles = {i: morceaux[i] for i in range(10) if i not in pannes}
        self.assertFalse(lrc.est_recuperable(disponibles))
        retrouves = lrc.decoder_partiel(disponibles)
        self.assertEqual(sorted(retrouves), [2, 3, 4, 5])
        self.assertEqual(retrouves[3], donnees[3])


if __name__ == "__main__":
    unittest.main(verbosity=2)
