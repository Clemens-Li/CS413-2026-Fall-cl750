"""Development entry point. Run with: python app.py"""

from dbservice import create_app

# Spawned Windows interpreter workers re-import the main module as __mp_main__.
# Do not start a second database service or clear live cursors in those workers.
if __name__ != "__mp_main__":
    app = create_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, threaded=True)
