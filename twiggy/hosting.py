"""Shared origin and host settings for the API boundary and MCP transport."""
import os
import re


def _render_host():
    host = os.getenv("RENDER_EXTERNAL_HOSTNAME", "").strip().lower()
    if host and not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.onrender\.com", host):
        raise ValueError("Expected Render's exact onrender.com hostname.")
    return host


def extra_hosts():
    hosts = [h.strip() for h in os.getenv("EXTRA_HOSTS", "").split(",") if h.strip()]
    if host := _render_host():
        hosts.append(host)
    return hosts


def extra_origins():
    origins = {o.strip() for o in os.getenv("EXTRA_ORIGINS", "").split(",") if o.strip()}
    if host := _render_host():
        origins.add("https://" + host)
    return origins
