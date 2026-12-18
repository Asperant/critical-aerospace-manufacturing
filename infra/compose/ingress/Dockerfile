FROM caddy:2.11.1-alpine

# The upstream binary has cap_net_bind_service. In this service all listeners are
# unprivileged ports, so copy it to an entrypoint without that file capability.
# This lets the container keep cap_drop=ALL and no-new-privileges as non-root.
RUN cp /usr/bin/caddy /usr/bin/caddy-unprivileged \
    && chmod 0755 /usr/bin/caddy-unprivileged \
    && chown -R 100:100 /data /config

ENTRYPOINT ["/usr/bin/caddy-unprivileged"]
CMD ["run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
