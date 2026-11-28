"""
Découpage d'un fichier en k morceaux de données, et l'opération inverse.

Deux façons de découper :

- "contigu" (fichiers ordinaires) : le morceau i contient les octets
  [i x t, (i+1) x t[, où t est la taille d'un morceau. Le dernier morceau
  est complété par des zéros (padding).

- "lignes_entrelacees" (images) : on découpe les PIXELS BRUTS ligne par
  ligne, et le morceau i reçoit les lignes i, i+k, i+2k... Pourquoi ?
  Si un morceau est perdu, on ne perd pas une bande de 1/k de l'image
  d'un seul bloc, mais une ligne sur k, répartie sur toute la hauteur :
  chaque ligne perdue a alors des voisines intactes qui permettent de la
  deviner (voir images.interpoler_lignes).

Le réassemblage accepte des morceaux MANQUANTS : ils sont remplacés par
des zéros. C'est la base du mode dégradé.
"""

CONTIGU = "contigu"
LIGNES_ENTRELACEES = "lignes_entrelacees"


def division_haute(a, b):
    """Division entière arrondie au-dessus : division_haute(7, 3) = 3."""
    return -(-a // b)


# ----------------------------------------------------------------------
# Découpage contigu
# ----------------------------------------------------------------------
def decouper_contigu(contenu, k):
    """Renvoie (k morceaux de même taille, taille d'un morceau, padding ajouté)."""
    taille_morceau = max(1, division_haute(len(contenu), k))
    padding = taille_morceau * k - len(contenu)
    complet = contenu + bytes(padding)
    morceaux = [complet[i * taille_morceau:(i + 1) * taille_morceau] for i in range(k)]
    return morceaux, taille_morceau, padding


def assembler_contigu(morceaux, k, taille_morceau, taille):
    """morceaux : {index: bytes}, les absents deviennent des zéros. Retire le padding."""
    vide = bytes(taille_morceau)
    return b"".join(morceaux.get(i, vide) for i in range(k))[:taille]


def plages_perdues_contigu(perdus, taille_morceau, taille):
    """
    Plages d'octets [début, fin[ du fichier d'origine qui sont perdues.
    Deux morceaux perdus qui se suivent donnent une seule plage.
    """
    plages = []
    for index in sorted(perdus):
        debut, fin = index * taille_morceau, min((index + 1) * taille_morceau, taille)
        if debut >= fin:
            continue                      # morceau qui ne contenait que du padding
        if plages and plages[-1][1] == debut:
            plages[-1][1] = fin
        else:
            plages.append([debut, fin])
    return plages


# ----------------------------------------------------------------------
# Découpage par lignes entrelacées (images)
# ----------------------------------------------------------------------
def lignes_du_morceau(index, k, hauteur):
    """Numéros des lignes de l'image rangées dans le morceau 'index'."""
    return range(index, hauteur, k)


def decouper_lignes(pixels, octets_par_ligne, k):
    """
    pixels : octets bruts de l'image (Image.tobytes()), ligne après ligne.
    Renvoie (k morceaux, taille d'un morceau, padding ajouté).
    """
    hauteur = len(pixels) // octets_par_ligne
    lignes_par_morceau = max(1, division_haute(hauteur, k))
    taille_morceau = lignes_par_morceau * octets_par_ligne
    morceaux = []
    for index in range(k):
        lignes = [pixels[n * octets_par_ligne:(n + 1) * octets_par_ligne]
                  for n in lignes_du_morceau(index, k, hauteur)]
        morceau = b"".join(lignes)
        morceaux.append(morceau + bytes(taille_morceau - len(morceau)))
    padding = taille_morceau * k - len(pixels)
    return morceaux, taille_morceau, padding


def assembler_lignes(morceaux, k, hauteur, octets_par_ligne):
    """Remet chaque ligne à sa place. Les lignes des morceaux absents valent zéro (noir)."""
    image = bytearray(hauteur * octets_par_ligne)
    for index, morceau in morceaux.items():
        for rang, n in enumerate(lignes_du_morceau(index, k, hauteur)):
            ligne = morceau[rang * octets_par_ligne:(rang + 1) * octets_par_ligne]
            image[n * octets_par_ligne:(n + 1) * octets_par_ligne] = ligne
    return bytes(image)


def lignes_perdues(perdus, k, hauteur):
    """Numéros (triés) des lignes de l'image portées par les morceaux perdus."""
    return sorted(n for index in perdus for n in lignes_du_morceau(index, k, hauteur))


def plages_de_lignes(numeros):
    """[3, 4, 5, 9] -> [[3, 6], [9, 10]] : plus lisible dans une réponse JSON."""
    plages = []
    for n in sorted(numeros):
        if plages and plages[-1][1] == n:
            plages[-1][1] = n + 1
        else:
            plages.append([n, n + 1])
    return plages
