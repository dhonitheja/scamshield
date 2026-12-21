# Dashboard image. BACKEND_ORIGIN is baked into the /api rewrite at build time.
FROM node:22-alpine
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ARG BACKEND_ORIGIN=http://backend:8000
ENV BACKEND_ORIGIN=$BACKEND_ORIGIN
ARG VAULT_ORIGIN
ENV VAULT_ORIGIN=$VAULT_ORIGIN
ARG VAULT_LAB=0
ENV VAULT_LAB=$VAULT_LAB
RUN npm run build
USER node
EXPOSE 3000
CMD ["npm", "start"]
