from flask import Flask, render_template

import config
from database import init_db
from routes.task_routes import task_bp


# ============================================================
# APPLICATION CONFIGURATION
# ============================================================

app = Flask(__name__)
app.config.from_object(config)


# ============================================================
# BLUEPRINT REGISTRATION
# ============================================================

app.register_blueprint(task_bp, url_prefix="/api")


# ============================================================
# HOME PAGE
# ============================================================

@app.route("/")
def home():
    return render_template("index.html")


# ============================================================
# APPLICATION ENTRY POINT
# ============================================================

if __name__ == "__main__":
    init_db()
    app.run(debug=app.config["DEBUG"])