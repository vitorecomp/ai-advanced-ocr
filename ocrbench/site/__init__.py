"""Static GitHub Pages website generator and local preview server."""

from ocrbench.site.builder import build_site
from ocrbench.site.server import create_site_server, serve_site

__all__ = ["build_site", "create_site_server", "serve_site"]
