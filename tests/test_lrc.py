"""
Tests propres au codage LRC (lrc.py).

Lancer depuis la racine du projet :  python -m unittest discover -s tests -v
"""

import hashlib
import itertools
import random
import unittest

from codage import ErreurDecodage
from lrc import LRC, xor_morceaux


def donnees_aleatoires(k, taille, graine):
    generateur = random.Random(graine)
    return [bytes(generateur.randrange(256) for _ in range(taille)) for _ in range(k)]


def condition_maximalement_recuperable(lrc, pannes):
    """
    Combien de pannes un LRC "idéal" peut-il réparer ? Dans chaque groupe,
    la parité locale répare une panne ; ce qui reste, plus les parités
    globales perdues, doit tenir dans les r parités globales :
        somme sur les groupes de max(pannes_du_groupe - 1, 0) + pannes_globales <= r
    """
    pannes_globales = sum(1 for i in pannes if lrc.groupe_de(i) is None)
    surplus = 0
    for groupe in range(lrc.l):
        dans_groupe = sum(1 for i in pannes if i in lrc.membres_groupe(groupe))
        surplus += max(dans_groupe - 1, 0)
    return surplus + pannes_globales <= lrc.r


class TestStructure(unittest.TestCase):
    def setUp(self):
        self.lrc = LRC(6, 2, 2)

    def test_parametres_par_defaut(self):
        self.assertEqual((self.lrc.k, self.lrc.l, self.lrc.r, self.lrc.n), (6, 2, 2, 10))
        self.assertEqual(self.lrc.groupes, [[0, 1, 2], [3, 4, 5]])
        noms = [self.lrc.nom_morceau(i) for i in range(10)]
        self.assertEqual(noms, ["D1", "D2", "D3", "D4", "D5", "D6", "P1", "P2", "Q1", "Q2"])

    def test_parites_locales_sont_des_xor(self):
        donnees = donnees_aleatoires(6, 32, graine=1)
        morceaux = self.lrc.encoder(donnees)
        self.assertEqual(morceaux[:6], donnees)
        self.assertEqual(morceaux[6], xor_morceaux(donnees[0:3]))   # P1 = D1 ^ D2 ^ D3
        self.assertEqual(morceaux[7], xor_morceaux(donnees[3:6]))   # P2 = D4 ^ D5 ^ D6

    def test_coefficients_de_huang(self):
        # Groupe 1 : 4 bits de poids faible nuls ; groupe 2 : 4 bits de poids fort nuls.
        self.assertEqual(self.lrc.coefficients, [0x10, 0x20, 0x30, 0x01, 0x02, 0x03])


class TestRecuperabilite(unittest.TestCase):
    def test_toute_combinaison_de_3_pannes(self):
        lrc = LRC(6, 2, 2)
        for pannes in itertools.combinations(range(10), 3):
            survivants = [i for i in range(10) if i not in pannes]
            self.assertTrue(lrc.est_recuperable(survivants), pannes)

    def test_maximalement_recuperable(self):
        """On teste les 2^10 = 1024 ensembles de pannes : pas un de plus, pas un de moins."""
        lrc = LRC(6, 2, 2)
        for nb_pannes in range(11):
            for pannes in itertools.combinations(range(10), nb_pannes):
                survivants = [i for i in range(10) if i not in pannes]
                self.assertEqual(lrc.est_recuperable(survivants),
                                 condition_maximalement_recuperable(lrc, pannes), pannes)

    def test_86_pourcent_des_4_pannes(self):
        lrc = LRC(6, 2, 2)
        combinaisons = list(itertools.combinations(range(10), 4))
        recuperables = sum(lrc.est_recuperable([i for i in range(10) if i not in p])
                           for p in combinaisons)
        self.assertEqual((recuperables, len(combinaisons)), (180, 210))   # 85,7 %

    def test_groupe_entier_perdu(self):
        lrc = LRC(6, 2, 2)
        morceaux = lrc.encoder(donnees_aleatoires(6, 8, graine=2))
        perdus = {0, 1, 2, 6}                                   # D1, D2, D3 et P1
        disponibles = {i: morceaux[i] for i in range(10) if i not in perdus}
        with self.assertRaises(ErreurDecodage) as contexte:
            lrc.decoder(disponibles)
        message = str(contexte.exception)
        self.assertIn("irrécupérables", message)
        self.assertIn("D1, D2, D3, P1", message)


class TestReparationLocale(unittest.TestCase):
    def setUp(self):
        self.lrc = LRC(6, 2, 2)
        self.donnees = donnees_aleatoires(6, 40, graine=3)
        self.morceaux = self.lrc.encoder(self.donnees)

    def test_ne_lit_que_le_groupe(self):
        groupe_1, groupe_2 = [0, 1, 2, 6], [3, 4, 5, 7]
        for groupe in (groupe_1, groupe_2):
            for perdu in groupe:
                # On ne fournit QUE le groupe : aucune parité globale, aucune autre donnée.
                lus = {i: self.morceaux[i] for i in groupe if i != perdu}
                morceau, nb_lus = self.lrc.reconstruire_morceau(lus, perdu)
                self.assertEqual(morceau, self.morceaux[perdu])
                self.assertEqual(nb_lus, 3)

    def test_une_panne_par_groupe(self):
        # D2 et D5 perdus : deux réparations locales, 6 lectures en tout.
        disponibles = {i: self.morceaux[i] for i in range(10) if i not in (1, 4)}
        donnees_lues, nb_lus = self.lrc.decoder(disponibles)
        self.assertEqual(hashlib.sha256(b"".join(donnees_lues)).digest(),
                         hashlib.sha256(b"".join(self.donnees)).digest())
        self.assertEqual(nb_lus, 6)

    def test_deux_pannes_dans_un_groupe_passe_par_le_global(self):
        disponibles = {i: self.morceaux[i] for i in range(10) if i not in (0, 1)}
        plan = self.lrc.plan_lecture(disponibles, [0, 1])
        self.assertTrue(set(plan) & {8, 9}, "il faut au moins une parité globale")
        reconstruits, _nb_lus = self.lrc.reconstruire(disponibles, [0, 1])
        self.assertEqual([reconstruits[0], reconstruits[1]], self.morceaux[0:2])


class TestAutresParametres(unittest.TestCase):
    PARAMETRES = [(4, 2, 1), (6, 3, 2), (6, 1, 2), (12, 2, 2), (4, 2, 2)]

    def test_encode_decode_r_plus_1_pannes(self):
        for k, l, r in self.PARAMETRES:
            lrc = LRC(k, l, r)
            donnees = donnees_aleatoires(k, 6, graine=k + l + r)
            morceaux = lrc.encoder(donnees)
            for pannes in itertools.combinations(range(lrc.n), r + 1):
                disponibles = {i: morceaux[i] for i in range(lrc.n) if i not in pannes}
                with self.subTest(k=k, l=l, r=r, pannes=pannes):
                    self.assertEqual(lrc.decoder(disponibles)[0], donnees)

    def test_parametres_invalides(self):
        with self.assertRaises(ValueError):
            LRC(7, 2, 2)          # 7 données ne se répartissent pas en 2 groupes égaux
        with self.assertRaises(ValueError):
            LRC(9, 9, 1)          # 9 groupes : moins d'un bit de coefficient par groupe
        with self.assertRaises(ValueError):
            LRC(0, 1, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
