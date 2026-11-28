"""Flask application."""
from flask import Flask
from routes import register
from config import settings

app = Flask(__name__)
register(app)

if __name__ == "__main__":
    app.run(debug=settings.DEBUG)
