FROM python:3.11-slim

WORKDIR /app
RUN pip install --no-cache-dir flask==3.0.3

COPY noeud.py .

# Les morceaux sont rangés ici (un volume Docker est monté par-dessus).
RUN mkdir -p /data

# Affiche les print() immédiatement dans "docker logs".
ENV PYTHONUNBUFFERED=1
# Python s'arrête proprement sur SIGINT : "docker stop" est alors instantané
# au lieu d'attendre 10 secondes avant un SIGKILL.
STOPSIGNAL SIGINT

EXPOSE 5000
CMD ["python", "noeud.py"]
