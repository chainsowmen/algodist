# Prototype de stockage distribué avec codage Reed-Solomon

Projet d'algorithmique distribuée : un coordinateur (nœud central) répartit
chaque fichier sur N = k + m nœuds de stockage. Le fichier reste lisible
tant qu'au plus **m** nœuds sont en panne.

Tout est simulé dans un seul programme Python (pas de réseau). Seule la
bibliothèque standard est utilisée pour les maths ; matplotlib sert
uniquement au graphique.

## L'algorithme en bref

1. **Découpage** : le fichier est coupé en k morceaux de même taille
   (avec des zéros à la fin si besoin : le *padding*). La taille réelle est
   mémorisée pour retirer ce padding à la lecture.
2. **Encodage** : on multiplie le vecteur des k morceaux par une
   *matrice de distribution* F de taille (k+m) × k. Les k premières lignes
   de F sont l'identité, donc les k premiers morceaux codés sont les données
   elles-mêmes (code *systématique*) ; les m suivants sont des parités.
3. **Stockage** : le morceau i est envoyé sur le nœud i.
4. **Décodage** : avec n'importe quels k morceaux survivants, on prend les
   k lignes correspondantes de F, on inverse cette sous-matrice (Gauss-Jordan)
   et on retrouve les données : `D = A'^-1 × C'`.
5. **Réparation** : un nœud remplacé récupère son morceau en décodant les
   données, puis en réappliquant sa ligne de F.
6. **Mise à jour** : si le morceau de données j change, chaque parité est
   corrigée sans tout réencoder : `P_i' = P_i + F[k+i][j] × (D_j' − D_j)`.

### Pourquoi GF(2^8) ?

Les calculs se font dans le corps de Galois à 256 éléments : un élément =
un octet. L'addition est un XOR, la multiplication utilise des tables de
logarithmes (`gflog` / `gfilog`) construites avec le polynôme primitif
`0x11D`. Toutes les opérations restent dans [0, 255] et chaque élément non
nul a un inverse, ce qui permet de résoudre des systèmes linéaires.

### Pourquoi la matrice de Plank & Ding (2003) ?

Le tutoriel d'origine (Plank, CS-96-332) proposait une matrice dont
certaines sous-matrices k × k ne sont pas inversibles : certaines
combinaisons de pannes étaient irrécupérables. La correction (Plank & Ding,
CS-03-504) part d'une matrice de Vandermonde `V[i][j] = i^j` — dont toute
sous-matrice k × k est inversible — puis applique des **opérations sur les
colonnes** pour que le haut devienne l'identité. Les opérations sur les
colonnes conservent l'inversibilité de toutes les sous-matrices, donc le
code tolère vraiment *n'importe quelles* m pannes. Le test
`test_toute_sous_matrice_inversible` le vérifie exhaustivement.

## Organisation des fichiers

| Fichier           | Rôle |
|-------------------|------|
| `corps_galois.py` | Arithmétique GF(2^8) : addition, multiplication, division, inverse |
| `matrice.py`      | Produit matrice × vecteur, inversion par Gauss-Jordan |
| `reed_solomon.py` | Classe `ReedSolomon(k, m)` : matrice de distribution, `encoder`, `decoder` |
| `noeud.py`        | Classe `Noeud` : stocke des morceaux, peut tomber en panne |
| `central.py`      | Classe `Central` : écriture, lecture, réparation, mise à jour delta |
| `simulation.py`   | Scénarios commentés + Monte Carlo + graphique |
| `tests.py`        | Tests unitaires (`unittest`) |

## Lancer le code

Python 3.8 ou plus récent ; matplotlib pour le graphique
(`pip install matplotlib`).

```bash
python tests.py          # 27 tests unitaires
python simulation.py     # scénarios + graphique taux_reussite.png
```

Une panne simule la perte du disque : les morceaux du nœud sont effacés,
la réparation doit donc vraiment les recalculer.

## Exemple de sortie (`python simulation.py`)

```
======================================================================
Scénario 1 : écriture puis pannes tolérées (k=4, m=2)
======================================================================
  SHA-256 d'origine : e81d1e3c29bf4d1f...
[Central] Écriture de 'rapport.txt' (341 octets) : 4 morceaux de données + 2 de parité, 86 octets chacun
[Central] Nœud 0 en panne !
[Central] Lecture de 'rapport.txt' : morceaux absents [0]
[Central] Morceaux de données [0] reconstruits par décodage
  SHA-256 relu : e81d1e3c29bf4d1f... -> IDENTIQUE
[Central] Nœud 2 en panne !
[Central] Lecture de 'rapport.txt' : morceaux absents [0, 2]
[Central] Morceaux de données [0, 2] reconstruits par décodage
  SHA-256 relu : e81d1e3c29bf4d1f... -> IDENTIQUE
[Central] Nœud 0 remplacé, reconstruction de ses morceaux...
[Central]   'rapport.txt' : morceau 0 reconstruit à partir des morceaux [1, 3, 4, 5]
[Central] Nœud 2 remplacé, reconstruction de ses morceaux...
[Central]   'rapport.txt' : morceau 2 reconstruit à partir des morceaux [0, 1, 3, 4]
  Morceaux reconstruits identiques aux originaux : OK
[Central] Lecture de 'rapport.txt' directe (aucun décodage nécessaire)
  SHA-256 relu : e81d1e3c29bf4d1f... -> IDENTIQUE

======================================================================
Scénario 2 : 3 pannes (au-delà de la tolérance m=2)
======================================================================
[Central] Écriture de 'rapport.txt' (341 octets) : 4 morceaux de données + 2 de parité, 86 octets chacun
[Central] Nœud 0 en panne !
[Central] Nœud 4 en panne !
[Central] Nœud 5 en panne !
[Central] Lecture de 'rapport.txt' : morceaux absents [0, 4, 5]
[Central] ÉCHEC de lecture de 'rapport.txt' : Seulement 3 morceau(x) disponible(s), il en faut au moins 4
  Échec propre, exception attrapée : ErreurLecture(Seulement 3 morceau(x) disponible(s), il en faut au moins 4)

======================================================================
Scénario 3 : mise à jour d'un morceau avec la formule delta
======================================================================
[Central] Écriture de 'rapport.txt' (341 octets) : 4 morceaux de données + 2 de parité, 86 octets chacun
[Central] Mise à jour de 'rapport.txt', morceau 1 (formule delta)
[Central]   Parité du nœud 4 mise à jour
[Central]   Parité du nœud 5 mise à jour
  Parités delta == parités d'un réencodage complet : OK
[Central] Nœud 1 en panne !
[Central] Nœud 2 en panne !
[Central] Lecture de 'rapport.txt' : morceaux absents [1, 2]
[Central] Morceaux de données [1, 2] reconstruits par décodage
  SHA-256 relu : a11758d4f2b4e2f3... -> IDENTIQUE

======================================================================
Scénario 4 : Monte Carlo (1000 essais, pannes aléatoires)
======================================================================
  Pannes | Essais | Réussites |    Taux
  ---------------------------------------
       0 |    136 |       136 |  100.0%
       1 |    156 |       156 |  100.0%
       2 |    134 |       134 |  100.0%
       3 |    153 |         0 |    0.0%
       4 |    139 |         0 |    0.0%
       5 |    128 |         0 |    0.0%
       6 |    154 |         0 |    0.0%
  Graphique enregistré dans taux_reussite.png

Simulation terminée.
```

Le résultat du Monte Carlo illustre la propriété **MDS** (*Maximum Distance
Separable*) : 100 % de réussite jusqu'à m pannes, 0 % au-delà, quels que
soient les nœuds touchés. Avec la matrice incorrecte de 1996, pour
certains paramètres (k, m), des combinaisons de pannes pourtant ≤ m
deviennent irrécupérables.

![Taux de réussite](taux_reussite.png)

## Limites du prototype

- Pas de réseau ni de concurrence : les appels aux nœuds sont synchrones.
- La mise à jour exige que le nœud de données concerné soit vivant.
- Les performances ne sont pas visées : les calculs se font octet par
  octet en Python pur, pour rester lisibles.
