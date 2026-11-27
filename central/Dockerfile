# Construit depuis la racine du projet (voir docker-compose.yml) pour
# pouvoir copier le module Reed-Solomon existant sans le dupliquer.
FROM python:3.11-slim

WORKDIR /app
# docker : pour mettre les nœuds en panne depuis l'interface web
RUN pip install --no-cache-dir flask==3.0.3 requests==2.32.3 docker==7.1.0

# Module Reed-Solomon du projet (réutilisé tel quel).
COPY corps_galois.py matrice.py reed_solomon.py ./
COPY central/central.py central/journal_requetes.py central/pilote_docker.py central/interface.html ./

# Les métadonnées (taille d'origine des fichiers) sont gardées ici.
RUN mkdir -p /meta

ENV PYTHONUNBUFFERED=1
STOPSIGNAL SIGINT

EXPOSE 8000
CMD ["python", "central.py"]
