# plan-web — site de LTL Plan

nginx sert ce dossier tel quel sur https://plan.ltltv.com (voir `nginx/nginx.conf`) :
l'app web, `version.json` (lu par les apps pour afficher « Nouvelle version
disponible ») et la page de téléchargement `telecharger/` avec les fichiers
d'installation Mac, Windows et Android.

Le contenu du site n'est pas dans Git : il pèse environ 90 Mo et change à
chaque version. Seuls ce README et `publier.sh` sont suivis ; le reste est
ignoré (`.gitignore`) et vit uniquement sur le VPS.

## Publier une version

1. Franck prévient qu'une version est prête. Télécharger
   `ltl-plan-web-<version>.zip` dans l'onglet Releases du dépôt
   kazadifrank/ltl_tv_planning (dépôt privé : être connecté à GitHub).
2. Depuis la racine de ce dépôt, dans Git Bash :

   ```
   plan-web/publier.sh ~/Downloads/ltl-plan-web-<version>.zip
   ```

   Le script contrôle le zip, remplace tout l'ancien contenu du site sur le
   VPS, puis vérifie `version.json`, `telecharger/nouveautes.json` et les
   trois fichiers d'installation. Il utilise la clé SSH `~/.ssh/ltltv_deploy`.
3. Ouvrir https://plan.ltltv.com, se connecter (pas d'erreur CORS), puis
   prévenir Franck.

Aucune commande Django, aucune migration. Pour revenir en arrière, publier de
la même façon le zip de la version précédente.

Si Franck annonce un changement de l'API, appliquer et déployer d'abord le
changement de `backend/apps/planning`, puis publier le zip.
