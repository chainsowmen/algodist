# Construit depuis la racine du projet (voir docker-compose.yml) pour
# pouvoir copier le module Reed-Solomon existant sans le dupliquer.
FROM python:3.11-slim

WORKDIR /app
# docker : pour mettre les nœuds en panne depuis l'interface web
# pillow : pour stocker les images sous forme de pixels bruts
RUN pip install --no-cache-dir flask==3.0.3 requests==2.32.3 docker==7.1.0 pillow==11.0.0

# Modules de codage du projet (Reed-Solomon et LRC), réutilisés tels quels,
# et découpage / images, partagés avec le benchmark.
COPY corps_galois.py matrice.py codage.py reed_solomon.py lrc.py decoupage.py images.py ./
COPY central/central.py central/journal_requetes.py central/pilote_docker.py ./
COPY central/metriques.py central/metadonnees.py central/restitution.py ./
COPY central/interface.html central/comparaison.html ./

# Un JSON de métadonnées par fichier (<id>.json) et metriques.json sont gardés ici.
RUN mkdir -p /meta

ENV PYTHONUNBUFFERED=1
STOPSIGNAL SIGINT

EXPOSE 8000
CMD ["python", "central.py"]
