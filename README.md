# Huez Ski – conditions Alpe d'Huez

Appli web installable (PWA) : météo des 7 derniers et 7 prochains jours, ensoleillement, bulletin avalanche (BERA),
conseils par secteur du Grand Domaine, bouton secours et webcams.

- `index.html` : l'appli. `data.json` : les données du jour.
- `fetch.py` : récupère Open-Meteo et le BERA, calcule les notes et écrit les données (`python fetch.py > data.json`).
- `.github/workflows/update.yml` : lance `fetch.py` chaque matin sur GitHub et met `data.json` à jour.

Hébergement : GitHub Pages (Settings > Pages > Deploy from a branch > main / racine).
Sur téléphone : ouvrir l'adresse Pages, puis « Installer l'application » (Android) ou Partager > « Sur l'écran d'accueil » (iPhone).
