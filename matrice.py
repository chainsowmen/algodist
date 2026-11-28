"""
Opérations sur les matrices à coefficients dans GF(2^8).

Une matrice est simplement une liste de lignes, chaque ligne étant une
liste d'entiers entre 0 et 255. On reste volontairement sur des listes
Python (pas de numpy) pour que chaque opération soit explicite.
"""

from corps_galois import addition, multiplication, division


def matrice_identite(taille):
    """Renvoie la matrice identité taille x taille."""
    identite = []
    for i in range(taille):
        ligne = [0] * taille
        ligne[i] = 1
        identite.append(ligne)
    return identite


def copier_matrice(matrice):
    """Copie profonde : on ne veut jamais modifier la matrice de l'appelant."""
    return [list(ligne) for ligne in matrice]


def multiplier_matrice_vecteur(matrice, vecteur):
    """
    Calcule matrice x vecteur dans GF(2^8).

    Chaque coefficient du résultat est une "somme de produits", mais la
    somme est un XOR et le produit est la multiplication du corps.
    """
    if len(matrice[0]) != len(vecteur):
        raise ValueError("Dimensions incompatibles pour matrice x vecteur")

    resultat = []
    for ligne in matrice:
        somme = 0
        for coefficient, valeur in zip(ligne, vecteur):
            somme = addition(somme, multiplication(coefficient, valeur))
        resultat.append(somme)
    return resultat


def multiplier_matrices(matrice_a, matrice_b):
    """Calcule A x B dans GF(2^8) (utilisé surtout dans les tests)."""
    nb_lignes = len(matrice_a)
    nb_colonnes = len(matrice_b[0])
    taille_commune = len(matrice_b)
    if len(matrice_a[0]) != taille_commune:
        raise ValueError("Dimensions incompatibles pour A x B")

    resultat = []
    for i in range(nb_lignes):
        ligne = []
        for j in range(nb_colonnes):
            somme = 0
            for t in range(taille_commune):
                somme = addition(somme, multiplication(matrice_a[i][t], matrice_b[t][j]))
            ligne.append(somme)
        resultat.append(ligne)
    return resultat


def extraire_lignes(matrice, indices_lignes):
    """Construit la sous-matrice formée des lignes demandées (dans l'ordre donné)."""
    return [list(matrice[i]) for i in indices_lignes]


def inverser_matrice(matrice):
    """
    Inverse une matrice carrée par élimination de Gauss-Jordan.

    Principe : on écrit [A | I] puis on applique des opérations sur les
    lignes jusqu'à obtenir [I | A^-1]. Les opérations sont les mêmes
    qu'en algèbre réelle, mais avec l'arithmétique de GF(2^8) :
    - "soustraire" une ligne = la XORer,
    - "diviser" = multiplier par l'inverse dans le corps.

    Lève ValueError si la matrice n'est pas inversible.
    """
    taille = len(matrice)
    for ligne in matrice:
        if len(ligne) != taille:
            raise ValueError("Seule une matrice carrée peut être inversée")

    gauche = copier_matrice(matrice)       # deviendra l'identité
    droite = matrice_identite(taille)      # deviendra l'inverse

    for colonne in range(taille):
        # 1) Trouver un pivot non nul dans cette colonne (à partir de la
        #    diagonale). S'il n'y en a pas, la matrice est singulière.
        ligne_pivot = None
        for ligne in range(colonne, taille):
            if gauche[ligne][colonne] != 0:
                ligne_pivot = ligne
                break
        if ligne_pivot is None:
            raise ValueError("Matrice singulière : elle n'a pas d'inverse")

        # 2) Ramener le pivot sur la diagonale (échange de lignes).
        if ligne_pivot != colonne:
            gauche[colonne], gauche[ligne_pivot] = gauche[ligne_pivot], gauche[colonne]
            droite[colonne], droite[ligne_pivot] = droite[ligne_pivot], droite[colonne]

        # 3) Normaliser la ligne pour que le pivot vaille 1.
        pivot = gauche[colonne][colonne]
        if pivot != 1:
            gauche[colonne] = [division(x, pivot) for x in gauche[colonne]]
            droite[colonne] = [division(x, pivot) for x in droite[colonne]]

        # 4) Annuler tous les autres coefficients de la colonne, au-dessus
        #    ET en dessous (c'est ce qui distingue Gauss-Jordan de Gauss).
        for ligne in range(taille):
            facteur = gauche[ligne][colonne]
            if ligne == colonne or facteur == 0:
                continue
            for j in range(taille):
                gauche[ligne][j] = addition(gauche[ligne][j],
                                            multiplication(facteur, gauche[colonne][j]))
                droite[ligne][j] = addition(droite[ligne][j],
                                            multiplication(facteur, droite[colonne][j]))

    return droite


def rang_matrice(matrice):
    """
    Rang d'une matrice (pas forcément carrée) par élimination de Gauss.

    Utilisé par LRC : un ensemble de morceaux survivants permet de
    retrouver les k données si et seulement si leurs lignes de la matrice
    génératrice ont un rang égal à k (k équations indépendantes).
    """
    if not matrice:
        return 0
    lignes = copier_matrice(matrice)
    nb_colonnes = len(lignes[0])
    rang = 0
    for colonne in range(nb_colonnes):
        # Chercher un pivot non nul sous les lignes déjà traitées.
        pivot = next((i for i in range(rang, len(lignes)) if lignes[i][colonne] != 0), None)
        if pivot is None:
            continue
        lignes[rang], lignes[pivot] = lignes[pivot], lignes[rang]
        # Annuler la colonne dans les lignes du dessous.
        for i in range(rang + 1, len(lignes)):
            if lignes[i][colonne] == 0:
                continue
            facteur = division(lignes[i][colonne], lignes[rang][colonne])
            lignes[i] = [addition(a, multiplication(facteur, b))
                         for a, b in zip(lignes[i], lignes[rang])]
        rang += 1
    return rang


def combinaisons_unitaires(matrice):
    """
    Quelles colonnes (inconnues) peut-on isoler avec ces lignes (équations) ?

    On cherche, pour chaque inconnue j, une combinaison c des lignes telle
    que c x matrice = e_j (le vecteur qui vaut 1 en j et 0 ailleurs) : la
    même combinaison appliquée aux morceaux donne alors la donnée j.

    Méthode : Gauss-Jordan sur [matrice | I]. La partie droite garde la
    trace des combinaisons de lignes effectuées. À la fin, la donnée j est
    récupérable si et seulement si une ligne réduite vaut exactement e_j
    (les lignes réduites ont des pivots distincts, donc e_j ne peut pas
    s'obtenir autrement).

    Renvoie {j: combinaison (liste de len(matrice) coefficients)}.
    C'est ce qui permet le mode dégradé : même avec trop peu de morceaux
    pour TOUT décoder, certains sous-systèmes restent résolubles.
    """
    if not matrice:
        return {}
    gauche = copier_matrice(matrice)
    droite = matrice_identite(len(matrice))
    rang = 0
    for colonne in range(len(gauche[0])):
        pivot = next((i for i in range(rang, len(gauche)) if gauche[i][colonne] != 0), None)
        if pivot is None:
            continue
        gauche[rang], gauche[pivot] = gauche[pivot], gauche[rang]
        droite[rang], droite[pivot] = droite[pivot], droite[rang]
        _normaliser_ligne(gauche, droite, rang, gauche[rang][colonne])
        _annuler_colonne(gauche, droite, rang, colonne)
        rang += 1

    combinaisons = {}
    for ligne, combinaison in zip(gauche[:rang], droite[:rang]):
        non_nuls = [j for j, valeur in enumerate(ligne) if valeur != 0]
        if len(non_nuls) == 1:            # pivot normalisé à 1 : la ligne vaut e_j
            combinaisons[non_nuls[0]] = combinaison
    return combinaisons


def _normaliser_ligne(gauche, droite, ligne, pivot):
    """Divise la ligne (des deux côtés) par son pivot pour qu'il vaille 1."""
    gauche[ligne] = [division(x, pivot) for x in gauche[ligne]]
    droite[ligne] = [division(x, pivot) for x in droite[ligne]]


def _annuler_colonne(gauche, droite, ligne_pivot, colonne):
    """Annule la colonne dans toutes les autres lignes (au-dessus et en dessous)."""
    for i in range(len(gauche)):
        facteur = gauche[i][colonne]
        if i == ligne_pivot or facteur == 0:
            continue
        gauche[i] = [addition(a, multiplication(facteur, b))
                     for a, b in zip(gauche[i], gauche[ligne_pivot])]
        droite[i] = [addition(a, multiplication(facteur, b))
                     for a, b in zip(droite[i], droite[ligne_pivot])]
