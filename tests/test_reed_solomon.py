"""
Tests unitaires du prototype Reed-Solomon (corps, matrices, RS, central local).

Lancer tous les tests depuis la racine du projet :
    python -m unittest discover -s tests -v
"""

import itertools
import random
import unittest

import corps_galois as gf
from matrice import (inverser_matrice, matrice_identite, multiplier_matrices,
                     multiplier_matrice_vecteur, extraire_lignes)
from reed_solomon import ReedSolomon, ErreurDecodage
from central import Central, ErreurLecture


def multiplication_lente(a, b):
    """
    Multiplication "à la main" (décalages + réduction), indépendante des
    tables : elle sert de référence pour vérifier gflog / gfilog.
    """
    resultat = 0
    while b:
        if b & 1:
            resultat ^= a
        b >>= 1
        a <<= 1
        if a & 0x100:
            a ^= gf.POLYNOME_PRIMITIF
    return resultat


class TestCorpsGalois(unittest.TestCase):
    def test_tables_completes(self):
        # 2 est générateur : ses 255 puissances sont tous les éléments non nuls.
        self.assertEqual(sorted(gf.gfilog), list(range(1, 256)))
        for a in range(1, 256):
            self.assertEqual(gf.gfilog[gf.gflog[a]], a)

    def test_valeur_connue(self):
        # x^8 = x^4 + x^3 + x^2 + 1 = 0x1D modulo 0x11D
        self.assertEqual(gf.gfilog[8], 0x1D)

    def test_addition_est_xor(self):
        self.assertEqual(gf.addition(0b1010, 0b0110), 0b1100)
        for a in range(256):
            self.assertEqual(gf.addition(a, a), 0)          # a + a = 0
            self.assertEqual(gf.soustraction(a, 0), a)

    def test_multiplication_contre_reference(self):
        for a in range(256):
            for b in range(256):
                self.assertEqual(gf.multiplication(a, b), multiplication_lente(a, b))

    def test_neutres_et_zero(self):
        for a in range(256):
            self.assertEqual(gf.multiplication(a, 1), a)
            self.assertEqual(gf.multiplication(a, 0), 0)

    def test_division_et_inverse(self):
        for a in range(1, 256):
            self.assertEqual(gf.multiplication(a, gf.inverse(a)), 1)
            for b in range(1, 256, 7):
                self.assertEqual(gf.division(gf.multiplication(a, b), b), a)
        self.assertEqual(gf.division(0, 5), 0)

    def test_division_par_zero(self):
        with self.assertRaises(ZeroDivisionError):
            gf.division(3, 0)
        with self.assertRaises(ZeroDivisionError):
            gf.inverse(0)

    def test_distributivite(self):
        generateur = random.Random(1)
        for _ in range(2000):
            a, b, c = (generateur.randrange(256) for _ in range(3))
            gauche = gf.multiplication(a, gf.addition(b, c))
            droite = gf.addition(gf.multiplication(a, b), gf.multiplication(a, c))
            self.assertEqual(gauche, droite)

    def test_puissance(self):
        self.assertEqual(gf.puissance(0, 0), 1)
        self.assertEqual(gf.puissance(0, 3), 0)
        for a in range(256):
            attendu = 1
            for exposant in range(6):
                self.assertEqual(gf.puissance(a, exposant), attendu)
                attendu = gf.multiplication(attendu, a)


class TestMatrice(unittest.TestCase):
    def test_inverse_identite(self):
        self.assertEqual(inverser_matrice(matrice_identite(5)), matrice_identite(5))

    def test_inverse_matrices_aleatoires(self):
        generateur = random.Random(2)
        nb_inversees = 0
        for _ in range(200):
            taille = generateur.randint(1, 8)
            matrice = [[generateur.randrange(256) for _ in range(taille)] for _ in range(taille)]
            try:
                inverse = inverser_matrice(matrice)
            except ValueError:
                continue  # matrice aléatoire singulière : rare mais possible
            nb_inversees += 1
            self.assertEqual(multiplier_matrices(matrice, inverse), matrice_identite(taille))
            self.assertEqual(multiplier_matrices(inverse, matrice), matrice_identite(taille))
        self.assertGreater(nb_inversees, 150)

    def test_inverse_ne_modifie_pas_l_entree(self):
        matrice = [[0, 1], [1, 1]]
        copie = [list(ligne) for ligne in matrice]
        inverser_matrice(matrice)
        self.assertEqual(matrice, copie)

    def test_matrice_singuliere(self):
        # Deux lignes identiques : déterminant nul.
        with self.assertRaises(ValueError):
            inverser_matrice([[1, 2, 3], [4, 5, 6], [1, 2, 3]])
        with self.assertRaises(ValueError):
            inverser_matrice([[0, 0], [0, 0]])

    def test_matrice_vecteur(self):
        self.assertEqual(multiplier_matrice_vecteur(matrice_identite(3), [7, 8, 9]), [7, 8, 9])
        # [[2, 3]] x [1, 1] = 2 XOR 3 = 1
        self.assertEqual(multiplier_matrice_vecteur([[2, 3]], [1, 1]), [1])


class TestReedSolomon(unittest.TestCase):
    PARAMETRES = [(4, 2), (3, 3), (5, 3), (6, 4), (1, 2), (8, 0)]

    @staticmethod
    def donnees_aleatoires(k, taille, graine):
        generateur = random.Random(graine)
        return [bytes(generateur.randrange(256) for _ in range(taille)) for _ in range(k)]

    def test_matrice_systematique(self):
        for k, m in self.PARAMETRES:
            rs = ReedSolomon(k, m)
            self.assertEqual(rs.matrice_distribution[:k], matrice_identite(k))

    def test_toute_sous_matrice_inversible(self):
        """Propriété MDS : c'est exactement ce que la correction de 2003 garantit."""
        for k, m in self.PARAMETRES:
            rs = ReedSolomon(k, m)
            for lignes in itertools.combinations(range(k + m), k):
                inverser_matrice(extraire_lignes(rs.matrice_distribution, lignes))

    def test_encodage_systematique(self):
        rs = ReedSolomon(4, 2)
        donnees = self.donnees_aleatoires(4, 32, graine=3)
        morceaux = rs.encoder(donnees)
        self.assertEqual(len(morceaux), 6)
        self.assertEqual(morceaux[:4], donnees)

    def test_toutes_combinaisons_de_pannes(self):
        """Pour chaque nombre de pannes 0..m, on essaie TOUTES les combinaisons."""
        for k, m in self.PARAMETRES:
            rs = ReedSolomon(k, m)
            n = k + m
            donnees = self.donnees_aleatoires(k, 20, graine=k * 10 + m)
            morceaux = rs.encoder(donnees)
            for nb_pannes in range(m + 1):
                for pannes in itertools.combinations(range(n), nb_pannes):
                    disponibles = {i: morceaux[i] for i in range(n) if i not in pannes}
                    with self.subTest(k=k, m=m, pannes=pannes):
                        donnees_lues, _nb_lus = rs.decoder(disponibles)
                        self.assertEqual(donnees_lues, donnees)

    def test_reconstruction_de_chaque_morceau(self):
        rs = ReedSolomon(4, 2)
        morceaux = rs.encoder(self.donnees_aleatoires(4, 16, graine=4))
        for pannes in itertools.combinations(range(6), 2):
            disponibles = {i: morceaux[i] for i in range(6) if i not in pannes}
            for perdu in pannes:
                morceau, _nb_lus = rs.reconstruire_morceau(disponibles, perdu)
                self.assertEqual(morceau, morceaux[perdu])

    def test_trop_de_pannes(self):
        rs = ReedSolomon(4, 2)
        morceaux = rs.encoder(self.donnees_aleatoires(4, 8, graine=5))
        for pannes in itertools.combinations(range(6), 3):
            disponibles = {i: morceaux[i] for i in range(6) if i not in pannes}
            with self.assertRaises(ErreurDecodage):
                rs.decoder(disponibles)

    def test_mise_a_jour_delta(self):
        rs = ReedSolomon(4, 2)
        donnees = self.donnees_aleatoires(4, 16, graine=6)
        morceaux = rs.encoder(donnees)
        nouvelle = self.donnees_aleatoires(1, 16, graine=7)[0]
        for index in range(4):
            nouvelles_donnees = list(donnees)
            nouvelles_donnees[index] = nouvelle
            attendues = rs.encoder(nouvelles_donnees)
            for index_parite in range(2):
                parite = rs.mettre_a_jour_parite(morceaux[4 + index_parite], index_parite,
                                                 index, donnees[index], nouvelle)
                self.assertEqual(parite, attendues[4 + index_parite])

    def test_parametres_invalides(self):
        with self.assertRaises(ValueError):
            ReedSolomon(200, 100)
        with self.assertRaises(ValueError):
            ReedSolomon(0, 2)


class TestCentral(unittest.TestCase):
    def test_ecriture_lecture_avec_padding(self):
        # Tailles non multiples de k, y compris le fichier vide.
        for taille in [0, 1, 3, 4, 5, 17, 100]:
            central = Central(4, 2, verbeux=False)
            contenu = bytes(range(taille))
            central.ecrire_fichier("f", contenu)
            self.assertEqual(central.lire_fichier("f"), contenu)

    def test_toutes_pannes_tolerees_et_reparation(self):
        contenu = "Bonjour, ceci est un test de stockage distribué !".encode("utf-8")
        for pannes in itertools.combinations(range(6), 2):
            central = Central(4, 2, verbeux=False)
            central.ecrire_fichier("f", contenu)
            originaux = [noeud.lire("f") for noeud in central.noeuds]
            for id_noeud in pannes:
                central.noeuds[id_noeud].tomber_en_panne()
            self.assertEqual(central.lire_fichier("f"), contenu)
            for id_noeud in pannes:
                central.reparer_noeud(id_noeud)
            self.assertEqual([noeud.lire("f") for noeud in central.noeuds], originaux)

    def test_trop_de_pannes(self):
        central = Central(4, 2, verbeux=False)
        central.ecrire_fichier("f", "abc")
        for id_noeud in (0, 3, 5):
            central.noeuds[id_noeud].tomber_en_panne()
        with self.assertRaises(ErreurLecture):
            central.lire_fichier("f")

    def test_mise_a_jour(self):
        central = Central(4, 2, verbeux=False)
        central.ecrire_fichier("f", b"AAAABBBBCCCCDDDD")
        central.mettre_a_jour("f", 2, b"zzzz")
        # On perd le nœud modifié et une parité : la lecture doit voir la mise à jour.
        central.noeuds[2].tomber_en_panne()
        central.noeuds[4].tomber_en_panne()
        self.assertEqual(central.lire_fichier("f"), b"AAAABBBBzzzzDDDD")

    def test_mise_a_jour_taille_incorrecte(self):
        central = Central(4, 2, verbeux=False)
        central.ecrire_fichier("f", b"AAAABBBBCCCCDDDD")
        with self.assertRaises(ValueError):
            central.mettre_a_jour("f", 0, b"trop long")


if __name__ == "__main__":
    unittest.main(verbosity=2)
