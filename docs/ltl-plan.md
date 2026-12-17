# LTL Plan sur ltltv.com

LTL Plan est l'app de planning de l'équipe LTL TV (iPhone, Android, Mac, Windows, web), faite par Franck Kazadi. Son serveur vit dans ce projet : l'app Django `backend/apps/planning`, reprise du serveur de référence du dépôt [kazadifrank/ltl_tv_planning](https://github.com/kazadifrank/ltl_tv_planning). Le contrat avec l'app (adresses, JSON, règles) est dans le `docs/guide-api.md` de ce dépôt : les réponses doivent rester identiques.

## Adresses

| Quoi | Adresse |
|---|---|
| API (à donner à Franck) | `https://plan-api.ltltv.com/v1` |
| Agendas `.ics` | `https://plan-api.ltltv.com/calendar/…` |
| Administration | `https://ltltv.com/admin/`, section « LTL Plan — planning » |
| Site web de l'app | `https://plan.ltltv.com`, page de téléchargement `/telecharger/` (contenu publié sur le VPS, voir `plan-web/README.md`) |

## Ce qui diffère du serveur de référence

- **Réglages de l'API séparés de ceux du site.** Les vues du planning passent par `apps/planning/api.py`, qui leur applique la connexion par clé, le format d'erreur et l'absence de limites du serveur de référence. Le `REST_FRAMEWORK` du site (JWT, pagination, limites) n'est pas touché.
- **Administrateur de l'app = administrateur du site** (superutilisateur ou groupe « Admin »). `is_staff` désigne ici aussi les rédacteurs du site : ils n'ont dans l'app que les droits réglés pour eux.
- **« Membres et droits »** est une page à part (modèle proxy `TeamMember`), réservée aux administrateurs du site. Elle règle les droits dans l'app et les départements, jamais l'accès à l'admin ni les groupes du site. La page « Utilisateurs » du site reste inchangée.
- **Django 5.0 et Unfold 0.42**, ceux du site : le serveur de référence vise Django 5.2 et Unfold 0.110. Seule différence visible : dans « Membres et droits », les champs « Sur mesure » sont toujours affichés.
- **Fuseau horaire** : le site est en `Africa/Lubumbashi`, le planning compte en `Africa/Windhoek`. Les deux sont à UTC+2 toute l'année : les dates sont les mêmes.

## Variables d'environnement (`backend/.env` sur le serveur)

| Variable | Valeur |
|---|---|
| `ALLOWED_HOSTS` | ajouter `plan-api.ltltv.com` |
| `CORS_ALLOWED_ORIGINS` | ajouter `https://plan.ltltv.com` |
| `PUBLIC_URL` | `https://plan-api.ltltv.com` |
| `BREVO_API_KEY` | la clé Brevo transmise par Franck, jamais dans Git |
| `EMAIL_FROM` | `info@ltltv.com` (doit être un expéditeur validé dans le compte Brevo) |
| `EMAIL_ENABLED` | `true` |
| `REMINDERS_SECRET` | vide : les rappels passent par une tâche cron du VPS (`5 * * * *`, commande `send_reminders`, journal `/var/log/ltl-plan-reminders.log`), pas par l'appel HTTP |

## Mise en ligne, dans l'ordre

1. **DNS** (Hostinger) : deux enregistrements `A`, `plan-api` et `plan`, vers l'adresse IP du VPS (la même que `ltltv.com`).
2. **Sauvegarde** de la base sur le VPS :
   `docker compose exec -T db pg_dump -U ltltv ltltv > ~/ltltv-avant-planning.sql`
3. **Variables** : compléter `/opt/ltltv/backend/.env` (tableau ci-dessus).
4. **Déployer** : pousser sur `main`. Le workflow reconstruit, lance `migrate` (tables `planning_…`) et `setup_roles`.
5. **Certificat** : une fois le DNS propagé, étendre le certificat de `ltltv.com` aux deux sous-domaines, puis recharger nginx :
   ```
   certbot certonly --webroot -w /var/www/certbot --expand \
     -d ltltv.com -d www.ltltv.com -d plan-api.ltltv.com -d plan.ltltv.com
   docker compose exec nginx nginx -s reload
   ```
6. **Vérifier** : `https://plan-api.ltltv.com/` répond `{"status": "ok"}` ; la section « LTL Plan — planning » apparaît dans l'admin.
7. **E-mails** : `docker compose exec backend python manage.py send_test_email votre@adresse.com`.
8. **Comptes** : créer les comptes de l'équipe dans « Membres et droits » et régler leurs droits ; créer un compte de test administrateur pour Franck.
9. **Envoyer à Franck** l'adresse de l'API, celle de l'admin, celle du site web et le compte de test (en privé).
10. **Site web** : à chaque version, publier le zip de Franck avec `plan-web/publier.sh` (voir `plan-web/README.md`). Le contenu du site n'est pas dans Git.

## Tests

`python manage.py test apps.planning` : les 73 tests du serveur de référence, plus ceux propres à ltltv.com. Les tests de l'écran « Membres et droits » visent `/admin/planning/teammember/` au lieu de `/admin/auth/user/`, et le test « Administrateur » suit la règle de ltltv.com décrite plus haut.
