"""Local loopback HTTP preview server for ./bench report --serve."""

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ocrbench.errors import ConfigError


class _QuietHandler(SimpleHTTPRequestHandler):
    """Static file handler bound to output_dir with explicit clean logging."""

    def log_message(self, format: str, *args: object) -> None:
        return


def create_site_server(
    *,
    output_dir: Path,
    port: int = 8000,
    host: str = "127.0.0.1",
) -> ThreadingHTTPServer:
    """Create a ThreadingHTTPServer bound to loopback serving output_dir."""
    if not output_dir.is_dir():
        raise ConfigError(f"Built site directory does not exist: {output_dir}")
    if isinstance(port, bool) or not isinstance(port, int) or port < 0 or port > 65535:
        raise ConfigError(f"Port must be an integer between 0 and 65535, got {port!r}")
    handler = partial(_QuietHandler, directory=str(output_dir.resolve()))
    return ThreadingHTTPServer((host, port), handler)


def serve_site(*, output_dir: Path, port: int = 8000) -> None:
    """Serve built static website locally on 127.0.0.1 until interrupted."""
    server = create_site_server(output_dir=output_dir, port=port, host="127.0.0.1")
    bound_port = server.server_address[1]
    print(f"Serving OCR benchmark site at http://127.0.0.1:{bound_port}/ (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
