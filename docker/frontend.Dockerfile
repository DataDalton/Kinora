FROM node:26-alpine AS base

WORKDIR /app

# Install dependencies
COPY package.json package-lock.json* ./
RUN npm install

# Development stage
FROM base AS development

# Copy source code
COPY . .

# Expose port
EXPOSE 3000

# Start development server
CMD ["npm", "run", "dev"]

# Production build stage
FROM base AS builder

# Copy source code
COPY . .

# Build arguments. The API path is built into the browser code, and it defaults to the path
# Caddy serves the API at, so a build without arguments reaches the backend through the page's
# own address.
ARG NEXT_PUBLIC_API_URL=/api/v1
ARG NEXT_PUBLIC_WS_URL

# Set environment variables for build
ENV NEXT_PUBLIC_API_URL=${NEXT_PUBLIC_API_URL}
ENV NEXT_PUBLIC_WS_URL=${NEXT_PUBLIC_WS_URL}

# Build application
RUN npm run build

# Production stage
FROM node:26-alpine AS production

WORKDIR /app

# Copy package files
COPY package.json package-lock.json* ./

# Install production dependencies only
RUN npm install --omit=dev

# Copy built application
COPY --from=builder /app/.next ./.next
COPY --from=builder /app/public ./public
COPY --from=builder /app/next.config.js ./

# Run as the image's unprivileged node user, which owns .next so the image cache can write.
RUN chown -R node:node /app/.next
USER node

# Expose port
EXPOSE 3000

# Start the production server as the container's main process. Starting it through npm keeps
# an npm process resident beside it, which holds nearly as much memory as the server.
CMD ["node", "node_modules/next/dist/bin/next", "start"]
