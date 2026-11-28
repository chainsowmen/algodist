"""
Codage de Reed-Solomon systématique (k morceaux de données, m de parité).

Idée générale
-------------
On dispose de k morceaux de données D_0..D_{k-1} (de même taille). On
calcule n = k + m morceaux C = F x D, où F est une "matrice de
distribution" n x k.

- Les k premières lignes de F forment l'identité : les k premiers
  morceaux codés sont donc les données elles-mêmes (code "systématique").
  Lire un fichier sans panne ne coûte aucun calcul.
- Les m dernières lignes calculent les parités.

Propriété clé (code MDS) : n'importe quelles k lignes de F forment une
matrice inversible. Donc avec n'importe quels k morceaux survivants, on
peut résoudre le système et retrouver les données : le système tolère
jusqu'à m pannes.

Construction de F (Plank & Ding 2003, rapport CS-03-504)
--------------------------------------------------------
Le tutoriel original de Plank (CS-96-332) proposait une matrice qui
ne garantit PAS que toute sous-matrice k x k soit inversible : certaines
combinaisons de pannes devenaient irrécupérables. La correction consiste à :
1. partir d'une matrice de Vandermonde n x k, V[i][j] = i^j : toute
   sous-matrice k x k de V est inversible (déterminant de Vandermonde
   non nul car les i sont distincts) ;
2. appliquer des opérations élémentaires sur les COLONNES pour que le
   haut devienne l'identité. Une opération sur les colonnes revient à
   multiplier V à droite par une matrice inversible, ce qui conserve
   l'inversibilité de toutes les sous-matrices k x k.
"""

from codage import Codage, ErreurDecodage   # ErreurDecodage : ré-exportée pour les anciens imports
from corps_galois import addition, multiplication, division, puissance
from matrice import extraire_lignes, inverser_matrice, multiplier_matrice_vecteur


class ReedSolomon(Codage):
    nom = "rs"

    def __init__(self, k, m):
        if k < 1 or m < 0:
            raise ValueError("Il faut k >= 1 et m >= 0")
        # Les points de Vandermonde 0, 1, ..., n-1 doivent être distincts
        # dans GF(2^8), qui ne contient que 256 éléments.
        if k + m > 256:
            raise ValueError("k + m ne peut pas dépasser 256 dans GF(2^8)")

        self.k = k
        self.m = m
        self.n = k + m
        self.matrice_distribution = self._construire_matrice_distribution()
        # Nom commun à tous les codes (voir codage.py) : pour RS, la
        # matrice génératrice est exactement la matrice de distribution F.
        self.matrice_generatrice = self.matrice_distribution

    # ------------------------------------------------------------------
    # Construction de la matrice de distribution
    # ------------------------------------------------------------------
    def _construire_vandermonde(self):
        """Matrice n x k avec V[i][j] = i^j dans GF(2^8)."""
        return [[puissance(i, j) for j in range(self.k)] for i in range(self.n)]

    def _construire_matrice_distribution(self):
        """
        Transforme la Vandermonde pour que ses k premières lignes soient
        l'identité, uniquement avec des opérations sur les colonnes
        (algorithme décrit dans CS-03-504).
        """
        matrice = self._construire_vandermonde()

        for i in range(self.k):
            # a) S'assurer que F[i][i] != 0, en échangeant la colonne i
            #    avec une colonne j > i si nécessaire.
            if matrice[i][i] == 0:
                for j in range(i + 1, self.k):
                    if matrice[i][j] != 0:
                        self._echanger_colonnes(matrice, i, j)
                        break

            # b) Diviser la colonne i par F[i][i] pour que la diagonale vaille 1.
            diagonale = matrice[i][i]
            if diagonale != 1:
                for ligne in matrice:
                    ligne[i] = division(ligne[i], diagonale)

            # c) Annuler les autres coefficients de la ligne i :
            #    colonne_j <- colonne_j - F[i][j] * colonne_i.
            for j in range(self.k):
                facteur = matrice[i][j]
                if j == i or facteur == 0:
                    continue
                for ligne in matrice:
                    ligne[j] = addition(ligne[j], multiplication(facteur, ligne[i]))

        return matrice

    def tolerance(self):
        """Code MDS : n'importe quels k morceaux suffisent, donc m pannes quelconques."""
        return self.m

    def parametres(self):
        return {"k": self.k, "m": self.m}

    def nom_complet(self):
        return f"Reed-Solomon RS({self.k}, {self.m})"

    @staticmethod
    def _echanger_colonnes(matrice, col_a, col_b):
        for ligne in matrice:
            ligne[col_a], ligne[col_b] = ligne[col_b], ligne[col_a]

    # ------------------------------------------------------------------
    # Encodage
    # ------------------------------------------------------------------
    def encoder(self, donnees):
        """
        donnees : liste de k morceaux (bytes), tous de la même longueur.
        Renvoie la liste des n = k + m morceaux codés.

        On traite les octets "colonne par colonne" : pour chaque position,
        le vecteur des k octets de données est multiplié par F.
        """
        if len(donnees) != self.k:
            raise ValueError(f"Il faut exactement {self.k} morceaux de données")
        taille_morceau = len(donnees[0])
        if any(len(morceau) != taille_morceau for morceau in donnees):
            raise ValueError("Tous les morceaux doivent avoir la même taille")

        morceaux_codes = [bytearray(taille_morceau) for _ in range(self.n)]
        for position in range(taille_morceau):
            vecteur_donnees = [morceau[position] for morceau in donnees]
            vecteur_code = multiplier_matrice_vecteur(self.matrice_distribution, vecteur_donnees)
            for index_morceau in range(self.n):
                morceaux_codes[index_morceau][position] = vecteur_code[index_morceau]

        return [bytes(morceau) for morceau in morceaux_codes]

    # ------------------------------------------------------------------
    # Décodage
    # ------------------------------------------------------------------
    def plan_lecture(self, disponibles, voulus):
        """
        Quels morceaux lire pour obtenir les morceaux voulus ?

        - S'ils sont tous disponibles, on les lit directement.
        - Sinon, il faut décoder, et pour Reed-Solomon cela coûte TOUJOURS
          k morceaux, même pour réparer un seul morceau perdu : c'est le
          point faible que LRC cherche à corriger.
        """
        disponibles = sorted(set(disponibles))
        voulus = sorted(set(voulus))
        if all(i in disponibles for i in voulus):
            return voulus
        if len(disponibles) < self.k:
            raise ErreurDecodage(
                f"Seulement {len(disponibles)} morceau(x) disponible(s), "
                f"il en faut au moins {self.k}"
            )
        # N'importe quels k morceaux conviennent (propriété MDS). On prend
        # les plus petits indices : on favorise ainsi les morceaux de
        # données, ce qui simplifie A' (lignes de l'identité).
        return disponibles[: self.k]

    def decoder_donnees(self, morceaux_disponibles):
        """
        morceaux_disponibles : dictionnaire {index du morceau: bytes}.
        Renvoie (liste des k morceaux de données d'origine, nombre de morceaux lus).

        On garde k morceaux survivants, on extrait les k lignes
        correspondantes de F (matrice A'), et on résout A' x D = C'
        en calculant D = A'^-1 x C'.
        """
        indices_choisis = self.plan_lecture(morceaux_disponibles, range(self.k))

        # Cas facile : tous les morceaux de données sont là, rien à calculer.
        if indices_choisis == list(range(self.k)):
            return [morceaux_disponibles[i] for i in indices_choisis], self.k

        sous_matrice = extraire_lignes(self.matrice_distribution, indices_choisis)
        matrice_decodage = inverser_matrice(sous_matrice)

        morceaux_choisis = [morceaux_disponibles[i] for i in indices_choisis]
        taille_morceau = len(morceaux_choisis[0])
        donnees = [bytearray(taille_morceau) for _ in range(self.k)]
        for position in range(taille_morceau):
            vecteur_survivant = [morceau[position] for morceau in morceaux_choisis]
            vecteur_donnees = multiplier_matrice_vecteur(matrice_decodage, vecteur_survivant)
            for index_donnee in range(self.k):
                donnees[index_donnee][position] = vecteur_donnees[index_donnee]

        return [bytes(morceau) for morceau in donnees], len(indices_choisis)

    # decoder(), reconstruire() et reconstruire_morceau() viennent de la
    # classe Codage : on décode les données, puis on réapplique la ligne
    # de F du morceau perdu (comme avant, mais commun aux deux codes).

    # ------------------------------------------------------------------
    # Mise à jour incrémentale
    # ------------------------------------------------------------------
    def mettre_a_jour_parite(self, ancienne_parite, index_parite,
                             index_donnee, ancienne_donnee, nouvelle_donnee):
        """
        Formule delta : quand D_j devient D_j', chaque parité P_i devient
            P_i' = P_i + F[k+i][j] * (D_j' - D_j)
        car la parité est linéaire en les données. On évite ainsi de relire
        les k-1 autres morceaux de données.

        index_parite : numéro de la parité, entre 0 et m-1.
        index_donnee : numéro du morceau de données modifié, entre 0 et k-1.
        """
        coefficient = self.matrice_distribution[self.k + index_parite][index_donnee]
        nouvelle_parite = bytearray(len(ancienne_parite))
        for position in range(len(ancienne_parite)):
            delta = addition(nouvelle_donnee[position], ancienne_donnee[position])
            nouvelle_parite[position] = addition(ancienne_parite[position],
                                                 multiplication(coefficient, delta))
        return bytes(nouvelle_parite)
