import os
import sqlite3
from flask import Flask, render_template, request, redirect, url_for, send_file, session, jsonify, abort
from werkzeug.utils import secure_filename
import stripe
import requests
from io import BytesIO
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY","dev_secret")
stripe.api_key = os.environ.get("STRIPE_SECRET_KEY")
STRIPE_PUBLIC_KEY = os.environ.get("STRIPE_PUBLIC_KEY")
PRICE_ID = os.environ.get("STRIPE_PRICE_ID")
WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET")
PORTAL_RETURN_URL = os.environ.get("STRIPE_PORTAL_RETURN_URL","/account")
APP_BASE_URL = os.environ.get("APP_BASE_URL","http://localhost:5000")
REMOVE_BG_API_KEY = os.environ.get("REMOVE_BG_API_KEY")

DB_PATH = os.path.join(os.path.dirname(__file__), "app.db")

def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        c = conn.cursor()
        c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT,
            stripe_customer_id TEXT UNIQUE,
            is_subscribed INTEGER DEFAULT 0,
            current_period_end INTEGER
        )
        """)
        conn.commit()

init_db()

def get_user_by_customer(customer_id):
    with sqlite3.connect(DB_PATH) as conn:
        c = conn.cursor()
        row = c.execute("SELECT id,email,stripe_customer_id,is_subscribed,current_period_end FROM users WHERE stripe_customer_id=?",(customer_id,)).fetchone()
        if not row:
            return None
        return {"id":row[0], "email":row[1], "stripe_customer_id":row[2], "is_subscribed":bool(row[3]), "current_period_end":row[4]}

def upsert_user(email, customer_id, is_subscribed=False, current_period_end=None):
    with sqlite3.connect(DB_PATH) as conn:
        c = conn.cursor()
        existing = c.execute("SELECT id FROM users WHERE stripe_customer_id=?",(customer_id,)).fetchone()
        if existing:
            c.execute("UPDATE users SET email=?, is_subscribed=?, current_period_end=? WHERE stripe_customer_id=?", 
                      (email, int(is_subscribed), current_period_end, customer_id))
        else:
            c.execute("INSERT INTO users (email, stripe_customer_id, is_subscribed, current_period_end) VALUES (?,?,?,?)",
                      (email, customer_id, int(is_subscribed), current_period_end))
        conn.commit()

@app.route("/")
def index():
    subscribed = bool(session.get("is_subscribed", False))
    email = session.get("email")
    return render_template("index.html", subscribed=subscribed, email=email, stripe_public_key=STRIPE_PUBLIC_KEY, price_id=PRICE_ID)

@app.route("/account")
def account():
    subscribed = bool(session.get("is_subscribed", False))
    email = session.get("email")
    return render_template("account.html", subscribed=subscribed, email=email, stripe_public_key=STRIPE_PUBLIC_KEY)

@app.route("/create-checkout-session", methods=["POST"])
def create_checkout_session():
    data = request.get_json(silent=True) or {}
    email = data.get("email") or request.form.get("email")
    if not email:
        return jsonify({"error":"Missing email"}), 400

    # Create or reuse a Stripe customer by email for simplicity
    customers = stripe.Customer.search(query=f'email:"{email}"') if email else {"data":[]}
    if customers and customers.get("data"):
        customer = customers["data"][0]
    else:
        customer = stripe.Customer.create(email=email)

    try:
        session_obj = stripe.checkout.Session.create(
            mode="subscription",
            customer=customer.id,
            line_items=[{"price": PRICE_ID, "quantity": 1}], 
            success_url=f"{APP_BASE_URL}/success?session_id={{CHECKOUT_SESSION_ID}}",
            cancel_url=f"{APP_BASE_URL}/cancel"
        )
        # Tentatively store email in session
        session["email"] = email
        session["stripe_customer_id"] = customer.id
        return jsonify({"url": session_obj.url})
    except Exception as e:
        return jsonify({"error": str(e)}), 400

@app.route("/portal", methods=["POST"])
def portal():
    customer_id = session.get("stripe_customer_id")
    if not customer_id:
        return jsonify({"error":"Not logged in"}), 403
    return_url = PORTAL_RETURN_URL if PORTAL_RETURN_URL.startswith("http") else f"{APP_BASE_URL}{PORTAL_RETURN_URL}"
    portal = stripe.billing_portal.Session.create(customer=customer_id, return_url=return_url)
    return jsonify({"url": portal.url})

@app.route("/success")
def success():
    session_id = request.args.get("session_id")
    if session_id:
        cs = stripe.checkout.Session.retrieve(session_id, expand=["customer","subscription"])
        customer_id = cs.customer.id if hasattr(cs.customer, "id") else cs.customer
        sub = cs.subscription
        current_period_end = sub.current_period_end if sub else None
        email = cs.customer.email if hasattr(cs.customer, "email") else session.get("email")
        upsert_user(email, customer_id, True, current_period_end)
        session["is_subscribed"] = True
        session["stripe_customer_id"] = customer_id
        session["email"] = email
    return render_template("success.html")

@app.route("/cancel")
def cancel():
    return render_template("cancel.html")

@app.route("/webhook", methods=["POST"])
def webhook():
    payload = request.data
    sig_header = request.headers.get("Stripe-Signature")

    try:
        if WEBHOOK_SECRET:
            event = stripe.Webhook.construct_event(payload, sig_header, WEBHOOK_SECRET)
        else:
            event = stripe.Event.construct_from(request.get_json(), stripe.api_key)
    except Exception as e:
        return str(e), 400

    if event["type"] == "checkout.session.completed":
        cs = event["data"]["object"]
        customer_id = cs["customer"]
        sub_id = cs.get("subscription")
        email = cs.get("customer_details",{}).get("email")
        current_period_end = None
        if sub_id:
            sub = stripe.Subscription.retrieve(sub_id)
            current_period_end = sub.current_period_end
        upsert_user(email, customer_id, True, current_period_end)

    if event["type"] in ["customer.subscription.deleted","customer.subscription.paused","customer.subscription.canceled"]:
        sub = event["data"]["object"]
        customer_id = sub["customer"]
        user = get_user_by_customer(customer_id)
        if user:
            upsert_user(user["email"], customer_id, False, None)

    return "", 200

def user_is_subscribed():
    # Trust session first then verify with DB
    if session.get("is_subscribed"):
        return True
    customer_id = session.get("stripe_customer_id")
    if not customer_id:
        return False
    user = get_user_by_customer(customer_id)
    return bool(user and user["is_subscribed"])

@app.route("/upload", methods=["POST"])
def upload():
    # Allow one free try per session as teaser
    free_used = session.get("free_used", False)
    if not user_is_subscribed() and free_used:
        return jsonify({"error":"Subscription required"}), 402

    if "image" not in request.files:
        return jsonify({"error":"No image file"}), 400
    file = request.files["image"]
    if file.filename == "":
        return jsonify({"error":"Empty filename"}), 400

    filename = secure_filename(file.filename)
    img_bytes = file.read()

    # Call remove.bg API
    if not REMOVE_BG_API_KEY:
        return jsonify({"error":"Server missing REMOVE_BG_API_KEY"}), 500

    try:
        resp = requests.post(
            "https://api.remove.bg/v1.0/removebg",
            files={"image_file": (filename, img_bytes)},
            data={"size": "auto"},
            headers={"X-Api-Key": REMOVE_BG_API_KEY},
            timeout=60
        )
        if resp.status_code != 200:
            return jsonify({"error": f"remove.bg error {resp.status_code}: {resp.text}"}), 400

        session["free_used"] = True
        return send_file(BytesIO(resp.content), mimetype="image/png", as_attachment=True, download_name=f"no-bg-{filename}.png")
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/status")
def status():
    return jsonify({
        "subscribed": user_is_subscribed(),
        "email": session.get("email"),
        "customer": session.get("stripe_customer_id"),
    })

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
