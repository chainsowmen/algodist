"""
Codage LRC (Local Reconstruction Codes), comme dans Azure
(Huang et al., « Erasure Coding in Windows Azure Storage », USENIX ATC 2012).

Pourquoi LRC ?
--------------
Avec Reed-Solomon RS(6, 4), réparer UN seul morceau perdu oblige à lire
k = 6 morceaux sur le réseau. Or, dans un vrai centre de données, la
panne la plus fréquente de loin est la panne d'un seul disque. LRC
ajoute des parités "locales" pour que ce cas courant ne coûte que la
lecture d'un petit groupe.

Organisation pour LRC(6, 2, 2) sur 10 nœuds
-------------------------------------------
    index :  0   1   2   3   4   5   6   7   8   9
    nom   :  D1  D2  D3  D4  D5  D6  P1  P2  Q1  Q2
             └─ groupe 1 ─┘  └─ groupe 2 ─┘

    P1 = D1 + D2 + D3              (XOR : parité locale du groupe 1)
    P2 = D4 + D5 + D6              (XOR : parité locale du groupe 2)
    Q1 = a1.D1 + a2.D2 + a3.D3 + b1.D4 + b2.D5 + b3.D6       (dans GF(2^8))
    Q2 = a1².D1 + a2².D2 + a3².D3 + b1².D4 + b2².D5 + b3².D6

- 1 panne dans un groupe : on XOR les 3 autres membres du groupe
  -> 3 lectures au lieu de 6.
- Plusieurs pannes : on résout le système linéaire formé par TOUTES les
  parités survivantes (locales et globales).

Choix des coefficients (Huang et al., section 2.2)
-------------------------------------------------
Groupe 1 : a_i parmi les octets dont les 4 bits de poids faible sont nuls
(0x10, 0x20, 0x30...). Groupe 2 : b_i parmi les octets dont les 4 bits de
poids fort sont nuls (0x01, 0x02, 0x03...). Ces deux ensembles sont stables
par XOR et ne se croisent qu'en 0, donc on n'a jamais a_i + a_j = b_s + b_t.
C'est exactement la condition qui rend inversibles les systèmes à
2 pannes par groupe. Résultat : TOUTE combinaison de r + 1 = 3 pannes est
récupérable, et 86 % des combinaisons de 4 pannes (le code est
"maximally recoverable"). Le constructeur vérifie la première propriété,
les tests vérifient la seconde.
"""

from itertools import combinations

from codage import Codage, ErreurDecodage
from corps_galois import addition, puissance
from matrice import extraire_lignes, inverser_matrice, rang_matrice

BITS_PAR_OCTET = 8


class LRC(Codage):
    nom = "lrc"

    def __init__(self, k=6, l=2, r=2):
        if k < 1 or l < 1 or r < 0:
            raise ValueError("Il faut k >= 1, l >= 1 et r >= 0")
        if k % l != 0:
            raise ValueError("k doit être divisible par l (groupes de même taille)")
        self.k = k
        self.l = l
        self.r = r
        self.n = k + l + r
        self.taille_groupe = k // l
        # groupes[g] = index des morceaux de DONNÉES du groupe g.
        self.groupes = [list(range(g * self.taille_groupe, (g + 1) * self.taille_groupe))
                        for g in range(l)]
        self.coefficients = self._choisir_coefficients()
        self.matrice_generatrice = self._construire_matrice_generatrice()
        self._verifier_tolerance()

    # ------------------------------------------------------------------
    # Structure du code
    # ------------------------------------------------------------------
    def index_parite_locale(self, groupe):
        return self.k + groupe

    def index_parite_globale(self, numero):
        return self.k + self.l + numero

    def groupe_de(self, index):
        """Numéro du groupe d'un morceau, ou None pour une parité globale."""
        if index < self.k:
            return index // self.taille_groupe
        if index < self.k + self.l:
            return index - self.k
        return None

    def membres_groupe(self, groupe):
        """Les données du groupe ET sa parité locale (leur XOR vaut 0)."""
        return self.groupes[groupe] + [self.index_parite_locale(groupe)]

    def nom_morceau(self, index):
        if index < self.k:
            return f"D{index + 1}"
        if index < self.k + self.l:
            return f"P{index - self.k + 1}"
        return f"Q{index - self.k - self.l + 1}"

    def tolerance(self):
        """Toute combinaison de r + 1 pannes est récupérable (vérifié par le constructeur)."""
        return self.r + 1

    def parametres(self):
        return {"k": self.k, "l": self.l, "r": self.r}

    def nom_complet(self):
        return f"LRC({self.k}, {self.l}, {self.r})"

    def _choisir_coefficients(self):
        """
        Coefficient c_i de chaque donnée dans les parités globales.

        On découpe les 8 bits de l'octet en l tranches et chaque groupe
        n'utilise que sa tranche. Pour l = 2 : le groupe 1 prend les 4 bits
        de poids fort (0x10, 0x20, 0x30) et le groupe 2 les 4 bits de poids
        faible (0x01, 0x02, 0x03), voir l'explication en haut du fichier.
        """
        bits_par_groupe = BITS_PAR_OCTET // self.l
        valeurs_par_groupe = 2 ** bits_par_groupe - 1        # sans 0
        if bits_par_groupe == 0 or self.taille_groupe > valeurs_par_groupe:
            raise ValueError("Groupes trop grands ou trop nombreux pour GF(2^8)")

        coefficients = []
        for g in range(self.l):
            # Le groupe 0 prend les bits de poids FORT, comme les a_i de l'article.
            decalage = bits_par_groupe * (self.l - 1 - g)
            for position in range(self.taille_groupe):
                coefficients.append((position + 1) << decalage)
        return coefficients

    def _construire_matrice_generatrice(self):
        """
        Matrice n x k : la ligne i donne le morceau i en fonction des données.
            - k lignes de l'identité (code systématique) ;
            - l lignes de 1 sur le groupe : 1.x + 1.y + 1.z = x XOR y XOR z ;
            - r lignes c_i^1, c_i^2, ... pour les parités globales.
        """
        matrice = []
        for i in range(self.k):
            ligne = [0] * self.k
            ligne[i] = 1
            matrice.append(ligne)
        for groupe in self.groupes:
            matrice.append([1 if j in groupe else 0 for j in range(self.k)])
        for numero in range(self.r):
            matrice.append([puissance(c, numero + 1) for c in self.coefficients])
        return matrice

    def _verifier_tolerance(self):
        """Garantie demandée : toute combinaison de r + 1 pannes est récupérable."""
        nb_pannes = min(self.r + 1, self.n)
        for pannes in combinations(range(self.n), nb_pannes):
            survivants = [i for i in range(self.n) if i not in pannes]
            if not self.est_recuperable(survivants):
                raise ValueError(f"Coefficients invalides : les pannes "
                                 f"{self._noms(pannes)} seraient irrécupérables")

    def _noms(self, indices):
        return ", ".join(self.nom_morceau(i) for i in sorted(indices))

    # ------------------------------------------------------------------
    # Encodage
    # ------------------------------------------------------------------
    def encoder(self, donnees):
        """
        donnees : k morceaux (bytes) de même taille -> liste des k + l + r morceaux.

        On utilise la même boucle "matrice x octets" que Reed-Solomon pour
        que les temps d'encodage des deux codes soient comparables. Les
        lignes des parités locales ne contenant que des 1, elles calculent
        bien le XOR des morceaux du groupe.
        """
        if len(donnees) != self.k:
            raise ValueError(f"Il faut exactement {self.k} morceaux de données")
        if any(len(morceau) != len(donnees[0]) for morceau in donnees):
            raise ValueError("Tous les morceaux doivent avoir la même taille")
        return self.multiplier_par_positions(self.matrice_generatrice, donnees)

    # ------------------------------------------------------------------
    # Plan de lecture : local si possible, global sinon
    # ------------------------------------------------------------------
    def plan_lecture(self, disponibles, voulus):
        disponibles = set(disponibles)
        plan = self._plan_local(disponibles, voulus)
        if plan is not None:
            return plan
        return self._plan_global(disponibles, voulus)

    def _plan_local(self, disponibles, voulus):
        """
        Plan qui n'utilise que des réparations locales : chaque morceau
        manquant doit être le SEUL manquant de son groupe. Renvoie None si
        ce n'est pas possible (parité globale perdue, 2 pannes dans un
        groupe...) ou si ce plan lirait plus de k morceaux.
        """
        a_lire = set()
        for index in voulus:
            if index in disponibles:
                a_lire.add(index)
                continue
            groupe = self.groupe_de(index)
            if groupe is None:
                return None
            autres = [i for i in self.membres_groupe(groupe) if i != index]
            if not all(i in disponibles for i in autres):
                return None
            a_lire.update(autres)
        if len(a_lire) > self.k:
            return None
        return sorted(a_lire)

    def _plan_global(self, disponibles, voulus):
        """
        Choisit k morceaux disponibles dont les lignes sont indépendantes
        (rang k) : le système linéaire a alors une solution unique.

        On essaie les morceaux dans cet ordre : ceux qu'on veut, les
        données, les parités locales, puis les globales. Prendre d'abord
        les données rend la matrice à inverser plus simple.
        """
        ordre = sorted(disponibles, key=lambda i: (i not in voulus, i))
        choisis = []
        for index in ordre:
            essai = choisis + [index]
            if rang_matrice(extraire_lignes(self.matrice_generatrice, essai)) == len(essai):
                choisis = essai
            if len(choisis) == self.k:
                return sorted(choisis)

        perdus = [i for i in range(self.n) if i not in disponibles]
        raise ErreurDecodage(
            f"LRC({self.k},{self.l},{self.r}) : pannes irrécupérables "
            f"(morceaux perdus : {self._noms(perdus)}). Les morceaux restants "
            f"ne donnent que {len(choisis)} équation(s) indépendante(s) "
            f"pour {self.k} inconnues"
        )

    # ------------------------------------------------------------------
    # Reconstruction
    # ------------------------------------------------------------------
    def reconstruire(self, morceaux_disponibles, voulus):
        """
        Renvoie ({index: bytes} pour chaque morceau voulu, nombre de morceaux lus).

        Cas 1 (le plus fréquent) : chaque morceau manquant est seul dans son
        groupe -> XOR du reste du groupe, sans aucune multiplication.
        Cas 2 : on résout le système complet, comme Reed-Solomon.
        """
        voulus = list(voulus)
        plan = self._plan_local(set(morceaux_disponibles), voulus)
        if plan is not None:
            return self._reparer_localement(morceaux_disponibles, voulus), len(plan)
        return super().reconstruire(morceaux_disponibles, voulus)

    def _reparer_localement(self, morceaux_disponibles, voulus):
        reconstruits = {}
        for index in voulus:
            if index in morceaux_disponibles:
                reconstruits[index] = morceaux_disponibles[index]
            else:
                groupe = self.groupe_de(index)
                autres = [i for i in self.membres_groupe(groupe) if i != index]
                reconstruits[index] = xor_morceaux([morceaux_disponibles[i] for i in autres])
        return reconstruits

    def decoder_partiel(self, morceaux_disponibles):
        """
        Mode dégradé : on répare d'abord par XOR chaque donnée seule perdue
        dans son groupe (aucune multiplication), puis on confie le reste au
        décodage partiel commun, qui cherche les sous-systèmes résolubles
        (par exemple avec les parités globales).
        """
        morceaux = dict(morceaux_disponibles)
        for index in range(self.k):
            if index in morceaux:
                continue
            autres = [i for i in self.membres_groupe(self.groupe_de(index)) if i != index]
            if all(i in morceaux for i in autres):
                morceaux[index] = xor_morceaux([morceaux[i] for i in autres])
        return super().decoder_partiel(morceaux)

    def decoder_donnees(self, morceaux_disponibles):
        """
        Décodage global : on prend k morceaux indépendants (plan global),
        on inverse leur sous-matrice A' et on calcule D = A'^-1 x C'.
        Renvoie (k morceaux de données, nombre de morceaux lus).
        """
        choisis = self._plan_global(set(morceaux_disponibles), range(self.k))
        if choisis == list(range(self.k)):
            return [morceaux_disponibles[i] for i in choisis], self.k

        matrice_decodage = inverser_matrice(extraire_lignes(self.matrice_generatrice, choisis))
        morceaux_choisis = [morceaux_disponibles[i] for i in choisis]
        return self.multiplier_par_positions(matrice_decodage, morceaux_choisis), len(choisis)


def xor_morceaux(morceaux):
    """XOR octet par octet de plusieurs morceaux de même taille (= addition dans GF(2^8))."""
    resultat = bytearray(morceaux[0])
    for morceau in morceaux[1:]:
        for position, octet in enumerate(morceau):
            resultat[position] = addition(resultat[position], octet)
    return bytes(resultat)
