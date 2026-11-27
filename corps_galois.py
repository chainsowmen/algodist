def _construire_tables():
    """
    Construit les tables gflog et gfilog.

    gfilog[i] = 2^i dans GF(2^8)   (exponentielle)
    gflog[a]  = i tel que 2^i = a  (logarithme, défini pour a != 0)

    Pourquoi des tables ? La multiplication "à la main" de deux polynômes
    puis la réduction modulo le polynôme primitif est lente et facile à
    rater. Avec les logarithmes, a * b = 2^(log a + log b) : une addition
    d'entiers et deux lectures de tableau.
    """
    gflog = [0] * TAILLE_CORPS
    gfilog = [0] * ORDRE_MULTIPLICATIF

    valeur = 1
    for exposant in range(ORDRE_MULTIPLICATIF):
        gfilog[exposant] = valeur
        gflog[valeur] = exposant
        # Multiplier par x revient à décaler d'un bit vers la gauche.
        valeur = valeur << 1
        # Si on dépasse 8 bits (degré 8), on réduit modulo le polynôme
        # primitif. En GF(2), soustraire = XOR.
        if valeur & 0x100:
            valeur = valeur ^ POLYNOME_PRIMITIF

    return gflog, gfilog


gflog, gfilog = _construire_tables()


def addition(a, b):
    """Addition dans GF(2^8) : XOR bit à bit (pas de retenue en base 2 modulo 2)."""
    return a ^ b


def soustraction(a, b):
    """En caractéristique 2, -b = b, donc soustraire revient à additionner."""
    return a ^ b


def multiplication(a, b):
    """Multiplication via les logarithmes : a * b = 2^(log a + log b)."""
    # 0 n'a pas de logarithme : on traite ce cas à part.
    if a == 0 or b == 0:
        return 0
    somme_des_logs = gflog[a] + gflog[b]
    # Les exposants vivent modulo 255 car 2^255 = 1.
    return gfilog[somme_des_logs % ORDRE_MULTIPLICATIF]


def division(a, b):
    """Division via les logarithmes : a / b = 2^(log a - log b)."""
    if b == 0:
        raise ZeroDivisionError("Division par zéro dans GF(2^8)")
    if a == 0:
        return 0
    difference_des_logs = gflog[a] - gflog[b]
    # Le modulo Python renvoie toujours un résultat positif, ce qui gère
    # naturellement le cas où log a < log b.
    return gfilog[difference_des_logs % ORDRE_MULTIPLICATIF]


def inverse(a):
    """Inverse multiplicatif : l'unique b tel que a * b = 1."""
    if a == 0:
        raise ZeroDivisionError("0 n'a pas d'inverse dans GF(2^8)")
    return division(1, a)


def puissance(a, exposant):
    """
    Calcule a^exposant dans GF(2^8).

    Utile pour construire la matrice de Vandermonde. Par convention
    0^0 = 1 (comme en algèbre classique), ce qui donne une première ligne
    [1, 0, 0, ...] à la matrice.
    """
    if exposant == 0:
        return 1
    if a == 0:
        return 0
    return gfilog[(gflog[a] * exposant) % ORDRE_MULTIPLICATIF]
