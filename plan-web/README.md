# plan-web — LTL Plan web app

Served as-is on https://plan.ltltv.com by nginx (see `nginx/nginx.conf`).

Franck builds these files from the LTL Plan repository
(`flutter build web --dart-define=API_URL=https://plan-api.ltltv.com/v1`).
To publish a new version: replace everything in this folder with the files
he sends (keep this README), commit, push. `index.html` here is a placeholder
until the first version arrives.
