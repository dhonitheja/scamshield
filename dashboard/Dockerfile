# Dashboard image. BACKEND_ORIGIN is baked into the /api rewrite at build time.
FROM node:22-alpine
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ARG BACKEND_ORIGIN=http://backend:8000
ENV BACKEND_ORIGIN=$BACKEND_ORIGIN
RUN npm run build
USER node
EXPOSE 3000
CMD ["npm", "start"]
