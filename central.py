"""
Le nœud central (coordinateur).

Il ne stocke aucun morceau lui-même : il connaît seulement les
métadonnées (taille des fichiers, taille des morceaux) et orchestre les
nœuds de stockage. Le morceau numéro i d'un fichier est toujours placé
sur le nœud i : les nœuds 0..k-1 portent les données, les nœuds
k..k+m-1 portent les parités.
"""

from noeud import Noeud
from reed_solomon import ReedSolomon, ErreurDecodage


class ErreurLecture(Exception):
    """Levée quand un fichier ne peut pas être relu (trop de pannes)."""


class Central:
    def __init__(self, k=4, m=2, verbeux=True):
        self.k = k
        self.m = m
        self.n = k + m
        self.codeur = ReedSolomon(k, m)
        self.noeuds = [Noeud(i) for i in range(self.n)]
        # nom du fichier -> {"taille": octets utiles, "taille_morceau": octets}
        self.fichiers = {}
        # verbeux=False permet de faire taire les messages pendant les
        # milliers d'essais du test Monte Carlo.
        self.verbeux = verbeux

    def journal(self, message):
        if self.verbeux:
            print(f"[Central] {message}")

    # ------------------------------------------------------------------
    # Outils internes
    # ------------------------------------------------------------------
    def noeuds_vivants(self):
        return [noeud for noeud in self.noeuds if not noeud.en_panne]

    def _decouper(self, contenu):
        """
        Découpe le contenu en k morceaux de même taille.

        Reed-Solomon travaille sur des morceaux de taille identique : si la
        taille du fichier n'est pas un multiple de k, on complète avec des
        zéros (padding). La taille réelle est mémorisée pour retirer ce
        padding à la lecture.
        """
        # Arrondi supérieur de len / k ; au moins 1 octet pour gérer le
        # fichier vide sans cas particulier.
        taille_morceau = max(1, (len(contenu) + self.k - 1) // self.k)
        contenu_complete = contenu + bytes(taille_morceau * self.k - len(contenu))
        morceaux = []
        for i in range(self.k):
            debut = i * taille_morceau
            morceaux.append(contenu_complete[debut:debut + taille_morceau])
        return morceaux, taille_morceau

    def _collecter_morceaux(self, nom):
        """Interroge chaque nœud vivant et renvoie {index: morceau}."""
        morceaux_disponibles = {}
        for noeud in self.noeuds:
            if noeud.possede(nom):
                morceaux_disponibles[noeud.id] = noeud.lire(nom)
        return morceaux_disponibles

    def _verifier_fichier_connu(self, nom):
        if nom not in self.fichiers:
            raise KeyError(f"Fichier inconnu : {nom}")

    # ------------------------------------------------------------------
    # Opérations publiques
    # ------------------------------------------------------------------
    def ecrire_fichier(self, nom, contenu):
        """Découpe, encode, puis envoie un morceau par nœud."""
        if isinstance(contenu, str):
            contenu = contenu.encode("utf-8")

        donnees, taille_morceau = self._decouper(contenu)
        morceaux_codes = self.codeur.encoder(donnees)
        self.fichiers[nom] = {"taille": len(contenu), "taille_morceau": taille_morceau}

        self.journal(f"Écriture de '{nom}' ({len(contenu)} octets) : "
                     f"{self.k} morceaux de données + {self.m} de parité, "
                     f"{taille_morceau} octets chacun")

        for noeud, morceau in zip(self.noeuds, morceaux_codes):
            if noeud.en_panne:
                # On écrit quand même sur les autres : le morceau manquant
                # pourra être recalculé plus tard par reparer_noeud().
                self.journal(f"Nœud {noeud.id} en panne, son morceau n'est pas stocké")
            else:
                noeud.stocker(nom, morceau)

    def lire_fichier(self, nom):
        """Récupère les morceaux des nœuds vivants et décode si nécessaire."""
        self._verifier_fichier_connu(nom)
        morceaux_disponibles = self._collecter_morceaux(nom)

        absents = [i for i in range(self.n) if i not in morceaux_disponibles]
        if absents:
            self.journal(f"Lecture de '{nom}' : morceaux absents {absents}")

        try:
            donnees, _nb_lus = self.codeur.decoder(morceaux_disponibles)
        except ErreurDecodage as erreur:
            self.journal(f"ÉCHEC de lecture de '{nom}' : {erreur}")
            raise ErreurLecture(str(erreur)) from erreur

        donnees_absentes = [i for i in absents if i < self.k]
        if donnees_absentes:
            self.journal(f"Morceaux de données {donnees_absentes} reconstruits par décodage")
        else:
            self.journal(f"Lecture de '{nom}' directe (aucun décodage nécessaire)")

        contenu_complete = b"".join(donnees)
        # On retire le padding ajouté à l'écriture.
        return contenu_complete[: self.fichiers[nom]["taille"]]

    def reparer_noeud(self, id_noeud):
        """
        Remplace le nœud par une machine neuve, puis reconstruit chacun de
        ses morceaux à partir de k morceaux pris sur les autres nœuds.
        """
        noeud = self.noeuds[id_noeud]
        self.journal(f"Nœud {id_noeud} remplacé, reconstruction de ses morceaux...")
        noeud.remettre_en_service()

        for nom in self.fichiers:
            morceaux_disponibles = self._collecter_morceaux(nom)
            try:
                morceau, _nb_lus = self.codeur.reconstruire_morceau(morceaux_disponibles, id_noeud)
            except ErreurDecodage as erreur:
                self.journal(f"Impossible de reconstruire '{nom}' sur le nœud {id_noeud} : {erreur}")
                continue
            noeud.stocker(nom, morceau)
            self.journal(f"  '{nom}' : morceau {id_noeud} reconstruit à partir des "
                         f"morceaux {sorted(morceaux_disponibles)[: self.k]}")

    def mettre_a_jour(self, nom, index, nouvelles_donnees):
        """
        Remplace le morceau de données numéro index (0..k-1) et met à jour
        les parités avec la formule delta, sans réencoder tout le fichier.
        """
        self._verifier_fichier_connu(nom)
        if isinstance(nouvelles_donnees, str):
            nouvelles_donnees = nouvelles_donnees.encode("utf-8")
        if not 0 <= index < self.k:
            raise ValueError(f"L'index doit désigner un morceau de données (0..{self.k - 1})")
        taille_morceau = self.fichiers[nom]["taille_morceau"]
        if len(nouvelles_donnees) != taille_morceau:
            raise ValueError(f"Le nouveau morceau doit faire exactement {taille_morceau} octets")

        noeud_donnee = self.noeuds[index]
        if noeud_donnee.en_panne:
            # Choix de simplicité : on exige que le nœud de données soit
            # réparé avant de le modifier.
            raise ErreurLecture(f"Nœud {index} en panne : réparez-le avant la mise à jour")

        ancienne_donnee = noeud_donnee.lire(nom)
        noeud_donnee.stocker(nom, nouvelles_donnees)
        self.journal(f"Mise à jour de '{nom}', morceau {index} (formule delta)")

        for index_parite in range(self.m):
            noeud_parite = self.noeuds[self.k + index_parite]
            if noeud_parite.en_panne:
                # Rien à faire : son morceau est perdu de toute façon et
                # sera recalculé (à jour) lors de sa réparation.
                self.journal(f"  Nœud {noeud_parite.id} en panne, parité ignorée")
                continue
            ancienne_parite = noeud_parite.lire(nom)
            nouvelle_parite = self.codeur.mettre_a_jour_parite(
                ancienne_parite, index_parite, index, ancienne_donnee, nouvelles_donnees)
            noeud_parite.stocker(nom, nouvelle_parite)
            self.journal(f"  Parité du nœud {noeud_parite.id} mise à jour")
