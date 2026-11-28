"""
Interface commune aux codes correcteurs du projet (Reed-Solomon et LRC).

Pourquoi une classe de base ? Le central, le benchmark et les tests ne
doivent pas savoir QUEL code est utilisé : ils appellent encoder(),
plan_lecture() et reconstruire(), et chaque code fait le travail à sa
façon. Ajouter un troisième code ne demanderait donc aucun changement
ailleurs que dans fabrique_codage().

Vocabulaire
-----------
- n morceaux en tout, dont k morceaux de données (code systématique :
  les k premiers morceaux codés sont les données elles-mêmes).
- Un morceau est désigné par son index, de 0 à n-1.
- "disponibles" : index des morceaux que l'on PEUT lire (nœud vivant).
- "voulus" : index des morceaux que l'on veut obtenir (les k données pour
  une lecture, le morceau perdu pour une réparation).
"""

from corps_galois import addition, multiplication
from matrice import multiplier_matrice_vecteur


class ErreurDecodage(Exception):
    """Levée quand les morceaux disponibles ne suffisent pas : données perdues."""


class Codage:
    """
    Classe de base. Une sous-classe doit définir :
        nom, k, n, matrice_generatrice (n lignes, k colonnes),
        encoder(donnees) et plan_lecture(disponibles, voulus).
    """

    nom = "?"

    # ------------------------------------------------------------------
    # À définir par chaque code
    # ------------------------------------------------------------------
    def encoder(self, donnees):
        """donnees : k morceaux (bytes) de même taille -> liste des n morceaux codés."""
        raise NotImplementedError

    def plan_lecture(self, disponibles, voulus):
        """
        Renvoie la liste triée des index à lire pour obtenir les morceaux
        voulus, en lisant le moins possible. Lève ErreurDecodage si c'est
        impossible avec ces morceaux disponibles.
        """
        raise NotImplementedError

    # ------------------------------------------------------------------
    # Méthodes communes
    # ------------------------------------------------------------------
    def surcout(self):
        """Octets stockés / octets utiles : 10 morceaux pour 6 de données -> 1,67."""
        return self.n / self.k

    def nom_morceau(self, index):
        """Nom lisible d'un morceau : D1..Dk pour les données, P1.. pour les parités."""
        if index < self.k:
            return f"D{index + 1}"
        return f"P{index - self.k + 1}"

    def est_recuperable(self, disponibles):
        """Vrai si les données peuvent être relues avec ces morceaux."""
        try:
            self.plan_lecture(disponibles, range(self.k))
            return True
        except ErreurDecodage:
            return False

    def decoder(self, morceaux_disponibles):
        """
        morceaux_disponibles : {index: bytes}.
        Renvoie (liste des k morceaux de données, nombre de morceaux lus).
        """
        reconstruits, nb_lus = self.reconstruire(morceaux_disponibles, range(self.k))
        return [reconstruits[i] for i in range(self.k)], nb_lus

    def reconstruire_morceau(self, morceaux_disponibles, index_perdu):
        """Recalcule un seul morceau (donnée ou parité). Renvoie (bytes, nb lus)."""
        reconstruits, nb_lus = self.reconstruire(morceaux_disponibles, [index_perdu])
        return reconstruits[index_perdu], nb_lus

    def reconstruire(self, morceaux_disponibles, voulus):
        """
        Version générique : on décode toutes les données (decoder_donnees,
        propre à chaque code) puis on recalcule chaque morceau voulu avec
        sa ligne de la matrice génératrice. LRC la remplace pour ajouter
        la réparation locale.

        Renvoie ({index: bytes}, nombre de morceaux lus).
        """
        voulus = list(voulus)
        # Rien à calculer si tout est déjà là (cas d'une lecture sans panne).
        if all(i in morceaux_disponibles for i in voulus):
            return {i: morceaux_disponibles[i] for i in voulus}, len(set(voulus))

        donnees, nb_lus = self.decoder_donnees(morceaux_disponibles)
        reconstruits = {}
        for index in voulus:
            if index in morceaux_disponibles:
                reconstruits[index] = morceaux_disponibles[index]
            else:
                reconstruits[index] = self.calculer_morceau(donnees, index)
        return reconstruits, nb_lus

    def calculer_morceau(self, donnees, index):
        """Applique la ligne 'index' de la matrice génératrice aux k données."""
        ligne = self.matrice_generatrice[index]
        taille = len(donnees[0])
        morceau = bytearray(taille)
        for position in range(taille):
            valeur = 0
            for coefficient, donnee in zip(ligne, donnees):
                valeur = addition(valeur, multiplication(coefficient, donnee[position]))
            morceau[position] = valeur
        return bytes(morceau)

    @staticmethod
    def multiplier_par_positions(matrice, morceaux):
        """
        Calcule matrice x morceaux, octet par octet : pour chaque position,
        le vecteur des octets à cette position est multiplié par la
        matrice. Sert à l'encodage et au décodage des deux codes, ce qui
        rend leurs temps directement comparables.
        """
        taille = len(morceaux[0])
        resultat = [bytearray(taille) for _ in range(len(matrice))]
        for position in range(taille):
            vecteur = [morceau[position] for morceau in morceaux]
            produit = multiplier_matrice_vecteur(matrice, vecteur)
            for index, valeur in enumerate(produit):
                resultat[index][position] = valeur
        return [bytes(morceau) for morceau in resultat]


def proprietes_theoriques(codage, pannes_max=5):
    """
    Propriétés exactes du code, obtenues en essayant TOUTES les
    combinaisons de pannes (2^10 = 1024 au plus) : pas de hasard ici,
    contrairement au Monte Carlo du benchmark.
    """
    from itertools import combinations

    taux = {}
    for nb_pannes in range(pannes_max + 1):
        combinaisons = list(combinations(range(codage.n), nb_pannes))
        recuperables = sum(codage.est_recuperable(set(range(codage.n)) - set(pannes))
                           for pannes in combinaisons)
        taux[nb_pannes] = recuperables / len(combinaisons)

    # Tolérance garantie : le plus grand nombre de pannes TOUJOURS récupérable.
    tolerance = max(f for f in taux if all(taux[g] == 1 for g in range(f + 1)))

    # Lectures pour réparer 1 panne, en moyenne sur les n morceaux possibles.
    lectures = [len(codage.plan_lecture(set(range(codage.n)) - {perdu}, [perdu]))
                for perdu in range(codage.n)]
    return {
        "surcout": codage.surcout(),
        "tolerance_garantie": tolerance,
        "lectures_reparation_1_panne": sum(lectures) / len(lectures),
        "taux_recuperation": taux,
    }


def fabrique_codage(nom):
    """
    Renvoie le codage demandé, avec les paramètres du projet (10 nœuds) :
        "rs"  -> Reed-Solomon RS(6, 4)
        "lrc" -> LRC(6, 2, 2)
    """
    # Imports ici et pas en haut du fichier : reed_solomon.py et lrc.py
    # importent eux-mêmes ce module (pour hériter de Codage).
    from lrc import LRC
    from reed_solomon import ReedSolomon

    if nom == "rs":
        return ReedSolomon(6, 4)
    if nom == "lrc":
        return LRC(6, 2, 2)
    raise ValueError(f"Algorithme inconnu : {nom!r} (choisir 'rs' ou 'lrc')")


ALGORITHMES = ("rs", "lrc")
