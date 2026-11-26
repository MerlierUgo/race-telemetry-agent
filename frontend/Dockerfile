# syntax=docker/dockerfile:1
# Image de DÉVELOPPEMENT : serveur Vite avec hot reload (code monté depuis l'hôte).
FROM node:22-alpine

WORKDIR /app

# Couche dépendances : invalidée uniquement si le lockfile change.
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-fund --no-audit

COPY . .

EXPOSE 5173
CMD ["npm", "run", "dev"]
