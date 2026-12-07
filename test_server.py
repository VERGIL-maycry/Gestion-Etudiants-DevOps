import socket
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from wsgiref.simple_server import make_server

from app import DemoServer, create_app


class ServerTests(unittest.TestCase):
    def test_idle_browser_connection_does_not_block_other_requests(self):
        with TemporaryDirectory() as directory:
            application = create_app(Path(directory) / "server.db")
            with make_server("127.0.0.1", 0, application, server_class=DemoServer) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    address = ("127.0.0.1", server.server_port)
                    # Une préconnexion de navigateur reste ouverte sans envoyer
                    # de requête. Le serveur doit quand même répondre aux autres.
                    with socket.create_connection(address, timeout=2):
                        with urlopen(f"http://127.0.0.1:{server.server_port}/connexion", timeout=3) as response:
                            self.assertEqual(response.status, 200)
                            self.assertIn("Se connecter", response.read().decode())
                        with urlopen(f"http://127.0.0.1:{server.server_port}/health", timeout=3) as response:
                            self.assertEqual(response.read(), b'{"status":"ok"}')
                finally:
                    server.shutdown()
                    thread.join(timeout=3)
