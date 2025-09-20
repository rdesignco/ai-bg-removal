# rdesignco RemoveBG SaaS

A minimal Flask app that clones the core flow of remove.bg with Stripe subscriptions and remove.bg API integration.

## Features
- One free export per browser session
- Stripe Checkout for subscriptions
- Stripe Billing Portal for self serve management
- remove.bg API integration for background removal
- SQLite user store tied to Stripe Customer
- rdesignco dark UI styling

## Quickstart

1. **Create env file**
```
cp .env.example .env
# Fill in keys: STRIPE_PUBLIC_KEY, STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET, STRIPE_PRICE_ID, REMOVE_BG_API_KEY
# Set APP_BASE_URL to your public URL in production
```
2. **Install**
```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```
3. **Run server**
```
export FLASK_RUN_PORT=5000
python app.py
```
4. **Expose webhook locally** (example using Stripe CLI)
```
stripe listen --forward-to localhost:5000/webhook
```
5. **Create price in Stripe**
- Create a product with a recurring price
- Put the price id in `STRIPE_PRICE_ID`

6. **Deploy**
- You can run with gunicorn
```
gunicorn -w 2 -b 0.0.0.0:5000 app:app
```

## Notes
- For production set a strong FLASK_SECRET_KEY
- This app stores `is_subscribed` optimistically using webhooks; if webhooks fail, the app will still allow one free export per browser session

## Branding
- Dark minimal UI, high contrast, no rounded corners, aligned with rdesignco style
