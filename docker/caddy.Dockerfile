# Caddy with the Cloudflare DNS module. With a Cloudflare API token saved in Settings > Network,
# Caddy proves the public domain to Let's Encrypt through a DNS record, which works for a domain
# that points at the local network or a server without port 443 forwarded.
FROM caddy:2-builder AS builder
RUN xcaddy build --with github.com/caddy-dns/cloudflare

FROM caddy:2-alpine
COPY --from=builder /usr/bin/caddy /usr/bin/caddy
