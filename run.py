"""Start the site for local use: python run.py  (use waitress or gunicorn for production, see README)."""
from app import create_app

app = create_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
