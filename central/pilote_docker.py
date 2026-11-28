"""
Pilotage des conteneurs des nœuds depuis le central.

Le socket Docker de la machine (/var/run/docker.sock) est monté dans le
conteneur du central (voir docker-compose.yml). Le central peut donc faire
l'équivalent de "docker stop noeud3" ou "docker start noeud3" : c'est ce
qui permet de provoquer de vraies pannes depuis l'interface web.

Par sécurité, les fonctions publiques n'acceptent que les noms de la
liste NOEUDS : impossible d'arrêter le central ou un autre conteneur.
"""

_client = None


def _client_docker():
    """
    Connexion à Docker, créée à la première utilisation. L'import est fait
    ici pour que le central puisse être testé sans le paquet docker.
    """
    global _client
    if _client is None:
        import docker
        _client = docker.from_env()
    return _client


def _conteneur(nom):
    return _client_docker().containers.get(nom)


def docker_disponible():
    """Vrai si le socket Docker est accessible depuis le central."""
    try:
        return _client_docker().ping()
    except Exception:              # socket absent, droits insuffisants, etc.
        return False


def etat_conteneur(nom):
    """Renvoie "running", "exited", ... ou "inconnu" si Docker est injoignable."""
    try:
        conteneur = _conteneur(nom)
        conteneur.reload()
        return conteneur.status
    except Exception:
        return "inconnu"


def arreter(nom):
    """Équivalent de "docker stop" : le nœud tombe en panne."""
    _conteneur(nom).stop(timeout=2)


def demarrer(nom):
    """Équivalent de "docker start" : le nœud revient avec son disque."""
    _conteneur(nom).start()


def vider_disque(nom):
    """Simule un disque neuf : supprime tous les morceaux du nœud."""
    _conteneur(nom).exec_run(["sh", "-c", "rm -f /data/*"])
