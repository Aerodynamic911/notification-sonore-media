# Publication YouTube (Notification Sonore, @Notification-Sonore)

Envoi des vidéos YouTube (Shorts et vidéos longues) par l'API YouTube Data v3, sans Metricool.
TikTok, Instagram et Facebook restent sur Metricool.

- `jobs/*.json` : un fichier par vidéo. Le workflow `youtube-publish.yml` envoie chaque job de `main` qui n'a pas encore de fichier du même nom dans `results/` (toutes les heures à :19, ou « Run workflow »). Format : en tête de `upload.py`.
- `results/*.json` : écrit par le workflow (id et lien de la vidéo, date programmée, ou l'erreur).
- `staging/*.json` : jobs prêts mais NON envoyés ; en déplacer un dans `jobs/` pour l'envoyer.
- Nom des fichiers : `AAAA-MM-JJ_sujet.json` (date de publication).
- Toute vidéo programmée part en **privée + publishAt** (`publish_at` en UTC : 16h à Paris = 15:00Z en hiver, 14:00Z en été). Un `publish_at` passé ou à moins de 10 min est refusé.
- Le script vérifie à chaque envoi que le jeton ouvre bien la chaîne principale @Notification-Sonore (UCBBUNdaxdPyJMYjhb1Pds1Q, jamais la chaîne « Topic »), sinon rien n'est envoyé.
- Vidéo : adresse publique du fichier (fichier Metricool `static.metricool.com/...`, ou fichier de ce dépôt `https://raw.githubusercontent.com/Aerodynamic911/notification-sonore-media/main/...`).
- Changer une vidéo déjà envoyée : job avec `update_video_id` (date, confidentialité, titre, description, tags).
- Catégorie par défaut : 10 (Musique). Langue par défaut : fr.
- Secrets GitHub (Settings > Secrets and variables > Actions) : `YT_UPLOAD_CLIENT_ID`, `YT_UPLOAD_CLIENT_SECRET` (appli Google « Channel Publisher », projet video-publisher, commune aux marques) et `YT_UPLOAD_REFRESH_TOKEN` (jeton de la chaîne Notification Sonore, via OAuth Playground, scope youtube).
- Restent à faire à la main dans Studio (Chrome de l'iMac) : vidéo liée des Shorts, écrans de fin, fiches, tests A/B de miniatures.
- Textes publics : jamais de mention d'IA ni de technique ; appel à écouter (lien /ecouter/…/oyd) dans chaque description.
