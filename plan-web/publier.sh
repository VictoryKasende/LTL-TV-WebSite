#!/usr/bin/env bash
# Publie une version du site de LTL Plan (https://plan.ltltv.com) sur le VPS.
#
#   plan-web/publier.sh chemin/vers/ltl-plan-web-<version>.zip
#
# Le zip vient de l'onglet Releases du dépôt kazadifrank/ltl_tv_planning.
# Le script remplace tout le site par le contenu du zip, puis vérifie
# version.json, la page de téléchargement et le type du fichier Android.
set -euo pipefail

ZIP="${1:?Usage : $0 ltl-plan-web-<version>.zip}"
VPS="${LTL_VPS:-root@187.77.103.184}"
KEY="${LTL_VPS_KEY:-$HOME/.ssh/ltltv_deploy}"
SITE=/opt/ltltv/plan-web          # monté dans nginx sur /srv/plan-web
STAGE=/opt/ltltv/.plan-web-stage
SSH=(ssh -i "$KEY" -o BatchMode=yes "$VPS")

# 1. Le zip est-il complet et sans chemin dangereux ?
for f in index.html version.json telecharger/index.html; do
  unzip -l "$ZIP" "$f" >/dev/null 2>&1 || { echo "Il manque $f dans le zip." >&2; exit 1; }
done
if unzip -Z1 "$ZIP" | grep -qE '^/|(^|/)\.\.(/|$)'; then
  echo "Le zip contient un chemin suspect : publication annulée." >&2; exit 1
fi
VERSION=$(unzip -p "$ZIP" version.json | sed -n 's/.*"version" *: *"\([^"]*\)".*/\1/p')
echo "Version du zip : $VERSION"

# 2. Envoi dans un dossier d'attente sur le VPS (le site reste en ligne).
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
unzip -q "$ZIP" -d "$TMP/site"
"${SSH[@]}" "rm -rf $STAGE && mkdir -p $STAGE"
tar -C "$TMP/site" -cf - . | "${SSH[@]}" "tar -xf - --no-same-owner -C $STAGE"

# 3. Remplacement de tout l'ancien contenu (sauf ce README et ce script).
"${SSH[@]}" "set -e
  find $SITE -mindepth 1 -maxdepth 1 ! -name README.md ! -name publier.sh -exec rm -rf {} +
  cp -a $STAGE/. $SITE/
  rm -rf $STAGE
  chmod -R a+rX $SITE"

# 4. Vérifications.
echo "Vérification…"
t=$(date +%s)
online=$(curl -fsS "https://plan.ltltv.com/version.json?t=$t" | sed -n 's/.*"version" *: *"\([^"]*\)".*/\1/p')
[ "$online" = "$VERSION" ] || { echo "version.json en ligne : '$online' (attendu $VERSION)" >&2; exit 1; }
grep -q "$VERSION" <(curl -fsS "https://plan.ltltv.com/telecharger/nouveautes.json?t=$t") \
  || { echo "nouveautes.json ne montre pas $VERSION" >&2; exit 1; }
for f in LTL-Plan.dmg LTL-Plan-Setup.exe LTL-Plan.apk; do
  code=$(curl -s -o /dev/null -I -w '%{http_code} %{content_type}' "https://plan.ltltv.com/telecharger/$f")
  echo "  telecharger/$f : $code"
  case "$code" in 200*) ;; *) echo "$f n'est pas accessible" >&2; exit 1;; esac
done
echo "LTL Plan $VERSION est en ligne : https://plan.ltltv.com/telecharger/"
