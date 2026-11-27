"""
Un nœud de stockage simulé.

Dans un vrai système, ce serait une machine distante joignable par le
réseau. Ici, c'est un simple objet qui garde des morceaux en mémoire et
qui peut tomber en panne.
"""


class NoeudEnPanne(Exception):
    """Levée quand on essaie de lire ou d'écrire sur un nœud en panne."""


class Noeud:
    def __init__(self, id):
        self.id = id
        self.en_panne = False
        # nom du fichier -> morceau (bytes) détenu par ce nœud
        self.morceaux = {}

    def stocker(self, nom_fichier, morceau):
        if self.en_panne:
            raise NoeudEnPanne(f"Nœud {self.id} en panne : écriture impossible")
        self.morceaux[nom_fichier] = morceau

    def lire(self, nom_fichier):
        if self.en_panne:
            raise NoeudEnPanne(f"Nœud {self.id} en panne : lecture impossible")
        return self.morceaux[nom_fichier]

    def possede(self, nom_fichier):
        return not self.en_panne and nom_fichier in self.morceaux

    def tomber_en_panne(self):
        """
        On simule le pire cas : le disque est perdu. Les morceaux sont
        effacés, ce qui oblige à une vraie reconstruction lors de la
        réparation (on ne peut pas "tricher" en relisant l'ancien disque).
        """
        self.en_panne = True
        self.morceaux = {}

    def remettre_en_service(self):
        """Le nœud redémarre avec un disque neuf (donc vide)."""
        self.en_panne = False
        self.morceaux = {}

    def __repr__(self):
        etat = "EN PANNE" if self.en_panne else "OK"
        return f"Noeud({self.id}, {etat}, {len(self.morceaux)} morceau(x))"
