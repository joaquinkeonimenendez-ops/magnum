# Magnum

Lead management and demo generation system for selling websites to local businesses.

## Requirements

### Python Dependencies
```
pip install -r requirements.txt
```

### Playwright (for scraping/enrichment)
```
python -m playwright install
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

Create/edit `config.yaml` at the repo root. Minimal example:

```yaml
current_business_type: plumber
db_path: data/magnum.db
templates_dir: templates
demos_dir: output
leads_dir: leads
photos_dir: data/photos
demo_base_url: http://localhost:8000
```

Optional settings:
- `demo_buffer_size`, `template_buffer_size`, `default_sort`, `auto_reject_ignore_count`, `follow_up_default_days`
- `template_preview_lead_ids` (per business type)

Required for core usage:
- `current_business_type` (e.g., `plumber`)
- `db_path`, `templates_dir`, `demos_dir`, `leads_dir`

Optional integrations:
- **Stripe payments** (if you want payment links + webhook handling)
  ```yaml
  stripe:
    api_key: sk_test_your_key_here
    webhook_port: 5050
  ```
  The webhook secret is automatically obtained from the Stripe CLI on startup.

- **Discord notifications** (if you want sales notifications)
  ```yaml
  discord_webhook_url: https://discord.com/api/webhooks/...
  ```

- **Resend email** (if you want outbound email)
  ```yaml
  resend:
    api_key: re_...
    from_email: you@yourdomain.com
  ```

- **Cloudflare Pages deploy** (if you want hosted demos)
  ```yaml
  cloudflare:
    project_name: your-pages-project
  ```
  Requires Wrangler CLI:
  ```
  npm install -g wrangler
  wrangler login
  ```

## Running

```
python main.py
```
