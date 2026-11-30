import threading
import time
import os
import webview

from app import app, init_db


def run_server():

    init_db()

    app.run(
        host=os.environ.get("PARKNAV_HOST", "127.0.0.1"),
        port=5050,
        debug=False,
        use_reloader=False
    )


if __name__ == "__main__":

    server_thread = threading.Thread(
        target=run_server,
        daemon=True
    )

    server_thread.start()

    time.sleep(1)

    webview.create_window(
        "ParkNav - Smart Parking",
        "http://127.0.0.1:5050",
        width=1280,
        height=820,
        min_size=(900, 650),
        resizable=True
    )

    webview.start()