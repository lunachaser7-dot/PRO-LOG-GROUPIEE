import threading
import time
import urllib.request
import webview
from server import app

HOST = "127.0.0.1"
PORT = 5050
URL = f"http://{HOST}:{PORT}"


def start_flask():
    app.run(host=HOST, port=PORT, debug=False, use_reloader=False)


def wait_for_server(timeout=10.0):
    start = time.time()
    while time.time() - start < timeout:
        try:
            with urllib.request.urlopen(URL, timeout=1):
                return True
        except Exception:
            time.sleep(0.15)
    return False


if __name__ == "__main__":
    server_thread = threading.Thread(target=start_flask, daemon=True)
    server_thread.start()
    if not wait_for_server():
        raise RuntimeError("BudgetWise server did not start. Check the installation and try again.")

    webview.create_window(
        title="BudgetWise — Personal Finance & Logic Advisor",
        url=URL,
        width=1280,
        height=840,
        min_size=(960, 640),
    )
    webview.start()
