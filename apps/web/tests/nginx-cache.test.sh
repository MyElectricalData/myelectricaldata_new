#!/bin/sh
# Tests du cache et de la compression du front (MED-164)
#
# Lance le vrai nginx:alpine avec apps/web/nginx.conf, devant un faux build Vite
# (index.html, env.js, assets/ hachés) et vérifie ce que le NAVIGATEUR reçoit :
#   - /assets/<fichier haché> : Cache-Control public, max-age d'un an, immutable ;
#   - index.html, env.js et les routes SPA (/ecowatt) : no-cache, jamais immutable
#     (sinon un déploiement ne serait plus vu) ;
#   - un asset absent répond 404, pas index.html (qui serait mis en cache un an) ;
#   - gzip_static : le .gz précompilé au build est servi tel quel ;
#   - les en-têtes de sécurité (X-Frame-Options...) sont présents PARTOUT : un
#     add_header dans un bloc location masque ceux du bloc server.
#
# Usage : apps/web/tests/nginx-cache.test.sh   (Docker requis ; Rancher Desktop : PATH=$HOME/.rd/bin:$PATH)
set -u

WEB_DIR=${WEB_DIR:-$(cd "$(dirname "$0")/.." && pwd)}
DOCKER=${DOCKER:-docker}
# Sous WEB_DIR : Docker Desktop / Rancher Desktop ne partagent pas toujours le TMPDIR de macOS
HTML=$(mktemp -d "$WEB_DIR/.nginx-cache-test.XXXXXX")
FAIL=0
NAME=med-nginx-cache-$$

cleanup() {
  $DOCKER rm -f $NAME >/dev/null 2>&1
  rm -rf "$HTML"
}
trap cleanup EXIT

ok() { echo "ok   $1"; }
ko() { echo "FAIL $1"; FAIL=1; }

mkdir -p "$HTML/assets"
echo '<html>spa</html>' > "$HTML/index.html"
echo 'window.__ENV__={};' > "$HTML/env.js"
echo 'console.log("original");' > "$HTML/assets/index-x_nGo-um.js"
# Version précompilée : contenu DIFFÉRENT de l'original, pour prouver que c'est elle qui est servie
echo 'console.log("precompressed");' | gzip -9 > "$HTML/assets/index-x_nGo-um.js.gz"
echo 'body{}' > "$HTML/assets/index-C1g9Cfuy.css"
echo '<svg/>' > "$HTML/favicon.svg"

$DOCKER run -d --name $NAME \
  -v "$WEB_DIR/nginx.conf:/etc/nginx/conf.d/default.conf:ro" \
  -v "$HTML:/usr/share/nginx/html:ro" \
  --entrypoint /bin/sh nginx:alpine \
  -c 'mkdir -p /etc/nginx/api-proxy && echo "location /api/ { default_type application/json; return 200 \"{}\"; }" > /etc/nginx/api-proxy/api.conf && exec nginx -g "daemon off;"' >/dev/null

# Réponse complète (en-têtes + corps) vue du conteneur ; busybox wget -S écrit les en-têtes sur stderr
req() { path=$1; shift; $DOCKER exec $NAME wget -S -O- "$@" "http://127.0.0.1$path" 2>&1; }

i=0
while [ $i -lt 40 ]; do
  req / | grep -q 'spa' && break
  sleep 0.5; i=$((i + 1))
done
req / | grep -q 'spa' || { echo "FAIL nginx ne répond pas"; $DOCKER logs $NAME 2>&1 | tail -5; exit 1; }

# header <réponse> <nom> : valeur de l'en-tête (insensible à la casse), sans espaces de tête
header() { printf '%s\n' "$1" | grep -i "^ *$2:" | head -1 | sed 's/^[^:]*: *//' | tr -d '\r'; }

# 1. Asset haché : cache d'un an, immutable
r=$(req /assets/index-C1g9Cfuy.css)
cc=$(header "$r" Cache-Control)
case "$cc" in
  *immutable*max-age=31536000*|*max-age=31536000*immutable*) ok "asset haché : $cc" ;;
  *) ko "asset haché : Cache-Control attendu public, max-age=31536000, immutable, reçu '$cc'" ;;
esac
case "$cc" in
  *no-store*|*no-cache*) ko "asset haché : ne doit pas porter no-cache/no-store ('$cc')" ;;
  *) ok "asset haché : ni no-cache ni no-store" ;;
esac

# 2. index.html, env.js, route SPA : no-cache, jamais immutable
for p in / /index.html /env.js /ecowatt /consommation/2026; do
  r=$(req "$p")
  cc=$(header "$r" Cache-Control)
  case "$cc" in
    *immutable*) ko "$p : ne doit JAMAIS être immutable ('$cc')" ;;
    *no-cache*) ok "$p : $cc" ;;
    *) ko "$p : Cache-Control attendu no-cache, reçu '$cc'" ;;
  esac
done
req /ecowatt | grep -q 'spa' && ok "/ecowatt : repli SPA sur index.html" || ko "/ecowatt : repli SPA cassé"

# 3. Asset absent : 404, pas index.html mis en cache un an
r=$(req /assets/inexistant-AAAA.js)
if printf '%s\n' "$r" | grep -q 'HTTP/1.1 404'; then ok "asset absent : 404"; else ko "asset absent : 404 attendu (sinon index.html est servi sous un nom d'asset et caché un an)"; fi
case "$(header "$r" Cache-Control)" in
  *immutable*) ko "asset absent : la 404 ne doit pas être immutable" ;;
  *) ok "asset absent : 404 non immutable" ;;
esac

# 4. gzip_static : le .gz précompilé est servi quand le client accepte gzip
r=$(req /assets/index-x_nGo-um.js --header 'Accept-Encoding: gzip')
if [ "$(header "$r" Content-Encoding)" = gzip ]; then ok "gzip_static : Content-Encoding gzip"; else ko "gzip_static : Content-Encoding gzip attendu"; fi
body=$($DOCKER exec $NAME sh -c "wget -qO- --header 'Accept-Encoding: gzip' http://127.0.0.1/assets/index-x_nGo-um.js | gzip -dc 2>/dev/null")
case "$body" in
  *precompressed*) ok "gzip_static : le fichier .gz du build est servi tel quel" ;;
  *) ko "gzip_static : le .gz précompilé n'est pas servi (reçu '$body')" ;;
esac
# Sans Accept-Encoding gzip : l'original, non compressé
body=$($DOCKER exec $NAME wget -qO- http://127.0.0.1/assets/index-x_nGo-um.js)
case "$body" in
  *original*) ok "sans gzip accepté : fichier original" ;;
  *) ko "sans gzip accepté : fichier original attendu (reçu '$body')" ;;
esac

# 5. En-têtes de sécurité présents sur TOUTES les réponses (asset, index, env.js, SPA)
for p in /assets/index-C1g9Cfuy.css /index.html /env.js /ecowatt; do
  r=$(req "$p")
  missing=""
  for h in X-Frame-Options X-Content-Type-Options Referrer-Policy Permissions-Policy; do
    [ -n "$(header "$r" $h)" ] || missing="$missing $h"
  done
  if [ -z "$missing" ]; then ok "$p : en-têtes de sécurité complets"; else ko "$p : en-têtes de sécurité manquants :$missing"; fi
done

# 6. Vary: Accept-Encoding sur les ressources compressibles (les caches intermédiaires ne mélangent pas gzip et brut)
r=$(req /assets/index-x_nGo-um.js --header 'Accept-Encoding: gzip')
case "$(header "$r" Vary)" in
  *Accept-Encoding*) ok "Vary: Accept-Encoding" ;;
  *) ko "Vary: Accept-Encoding attendu sur un asset servi en gzip" ;;
esac

# 7. /api/ (proxy du client et de docker-compose) : nginx n'y ajoute AUCUN Cache-Control,
#    la politique de cache des réponses de l'API reste celle de l'API
r=$(req /api/accounts/me)
if printf '%s\n' "$r" | grep -q 'HTTP/1.1 200'; then ok "/api/ : proxy simulé répond 200"; else ko "/api/ : le proxy simulé ne répond pas 200"; fi
cc=$(header "$r" Cache-Control)
if [ -z "$cc" ]; then ok "/api/ : aucun Cache-Control ajouté par nginx"; else ko "/api/ : nginx ne doit pas ajouter de Cache-Control aux réponses de l'API (reçu '$cc')"; fi

[ $FAIL -eq 0 ] && echo "TOUT PASSE" || echo "ECHECS"
exit $FAIL
