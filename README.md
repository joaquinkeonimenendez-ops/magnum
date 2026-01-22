# WebsiteSeller

Lead management and demo generation system for selling websites to local businesses.

## Requirements

### Python Dependencies
```
pip install stripe rich pyyaml questionary
```

### Stripe CLI (for webhook forwarding)

The app automatically starts `stripe listen` on launch. Install the CLI:

**Windows (Scoop):**
```
scoop install stripe
```

**Windows (Manual):**
Download from https://stripe.com/docs/stripe-cli

**macOS:**
```
brew install stripe/stripe-cli/stripe
```

**Linux:**
```
# Debian/Ubuntu
apt install stripe

# Or download from https://stripe.com/docs/stripe-cli
```

After installing, login once:
```
stripe login
```

## Configuration

Copy `config.yaml.example` to `config.yaml` and set your Stripe API key:

```yaml
stripe:
  api_key: sk_test_your_key_here
  webhook_port: 5050
```

The webhook secret is automatically obtained from the Stripe CLI on startup.

## Running

```
python main.py
```
