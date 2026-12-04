# =============================================================================
# Stage 1: Dependencies (cached separately from code)
# =============================================================================
FROM node:20-alpine AS deps

WORKDIR /app

# Copy ONLY package files first (better cache)
COPY package*.json ./

# Install dependencies (cached if package-lock.json unchanged)
RUN npm ci

# =============================================================================
# Stage 2: Builder
# =============================================================================
FROM node:20-alpine AS builder

WORKDIR /app

# Copy dependencies from deps stage
COPY --from=deps /app/node_modules ./node_modules
COPY package*.json ./

# Copy source code (changes frequently)
COPY . .

# Build the application
# Note: VITE_* variables will be injected at runtime via env.js
RUN npm run build

# MED-164 : précompresser les assets hachés (servis par gzip_static, cf. nginx.conf), pour
# ne plus compresser ~780 Ko de JS à chaque requête sous la limite CPU du pod.
# Seuls les assets : env.js est réécrit au démarrage et n'a donc pas de .gz.
RUN find dist/assets -type f \( -name '*.js' -o -name '*.css' -o -name '*.svg' -o -name '*.json' \) \
      -exec sh -c 'gzip -9 -c "$1" > "$1.gz"' _ {} \;

# =============================================================================
# Stage 3: Production image
# =============================================================================
FROM nginx:alpine

# Apply Alpine security fixes not yet shipped in the upstream nginx:alpine image
# (e.g. CVE-2026-85091, zlib 1.3.2-r0 -> 1.3.2-r1)
RUN apk upgrade --no-cache

# Copy custom nginx config
COPY nginx.conf /etc/nginx/conf.d/default.conf
# Dossier du proxy /api optionnel (rempli par entrypoint.sh si API_PROXY_URL est définie)
RUN mkdir -p /etc/nginx/api-proxy

# Copy built files from builder
COPY --from=builder /app/dist /usr/share/nginx/html

# Copy entrypoint script for runtime env injection (env.js et proxy /api : runtime-config.sh,
# partagé avec l'image client)
COPY runtime-config.sh /runtime-config.sh
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /runtime-config.sh /entrypoint.sh

# Expose port
EXPOSE 80

# Use entrypoint to generate env.js at startup
ENTRYPOINT ["/entrypoint.sh"]
