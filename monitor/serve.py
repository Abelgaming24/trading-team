# Local-only server for the backtest monitor. Binds to 127.0.0.1 so nothing is exposed to the network.
import http.server, socketserver, os, webbrowser
PORT = int(os.environ.get("MONITOR_PORT", "8765"))
os.chdir(os.path.dirname(os.path.abspath(__file__)))
class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass
    def end_headers(self):
        self.send_header("Cache-Control", "no-store"); super().end_headers()
with socketserver.TCPServer(("127.0.0.1", PORT), Quiet) as httpd:
    url = f"http://127.0.0.1:{PORT}/"
    print("Monitor running at", url, "(Ctrl+C to stop)")
    try: webbrowser.open(url)
    except Exception: pass
    httpd.serve_forever()
