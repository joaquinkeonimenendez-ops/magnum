# Email API - Cloudflare Worker

A serverless email endpoint using Resend API.

## Setup

### 1. Install Wrangler (Cloudflare CLI)
```bash
npm install -g wrangler
```

### 2. Login to Cloudflare
```bash
npx wrangler login
```

### 3. Set your Resend API key as a secret
```bash
cd cloudflare-worker
npx wrangler secret put RESEND_API_KEY
# Paste: re_R4vok8L1_K9DtWTgKcobgxPAiwPL88VFe
```

### 4. Deploy
```bash
npx wrangler deploy
```

You'll get a URL like: `https://websiteseller-email-api.<your-subdomain>.workers.dev`

## Usage

### From JavaScript (frontend)
```javascript
const response = await fetch('https://websiteseller-email-api.YOUR_SUBDOMAIN.workers.dev', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({
    to: 'customer@example.com',
    reply_to: 'you@yourdomain.com',
    subject: 'Your Website Preview',
    message: 'Check out your new website!',
    business_name: 'Joes Plumbing'
  })
});

const result = await response.json();
console.log(result); // { success: true, email_id: "..." }
```

## Features

- **Input validation** - Validates email format and required fields
- **Rate limiting** - 10 emails per IP per hour
- **CORS protection** - Only allows requests from approved origins
- **XSS prevention** - Escapes HTML in email content

## Configuration

Edit `worker.js` to customize:
- `FROM_EMAIL` - Sender email address
- `ALLOWED_ORIGINS` - Which domains can call this API
- `RATE_LIMIT_MAX` - Max emails per IP per hour
