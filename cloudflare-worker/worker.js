/**
 * Cloudflare Worker - Email API + Lead Storage
 *
 * Routes:
 *   POST /email  - Send emails via Resend API (existing)
 *   POST /leads  - Store lead data in KV (API key required)
 *   GET  /leads  - Retrieve stored leads as JSON
 *
 * Deploy to Cloudflare Workers, then call from your frontend.
 */

// Configuration - Set RESEND_API_KEY as an environment variable in Cloudflare dashboard
const FROM_EMAIL = 'hello@mail.keonidesign.com';
const ALLOWED_ORIGINS = [
  'https://web-demos.pages.dev',
  'https://website-demo.pages.dev',
  'https://website-demo-7tq.pages.dev',
  'https://keonidesign.com',
  'https://www.keonidesign.com',
  'http://localhost:8000',
  'http://localhost:3000',
];

const MAX_LEADS = 50;

// Simple in-memory rate limiting (resets when worker restarts)
// For production, use Cloudflare KV or Durable Objects
const rateLimitMap = new Map();
const RATE_LIMIT_MAX = 10; // Max emails per IP per hour
const RATE_LIMIT_WINDOW = 60 * 60 * 1000; // 1 hour in ms

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const path = url.pathname;

    // Handle CORS preflight
    if (request.method === 'OPTIONS') {
      return handleCORS(request);
    }

    // Route: POST /leads — store lead data
    if (path === '/leads' && request.method === 'POST') {
      return handlePostLead(request, env);
    }

    // Route: GET /leads — retrieve stored leads
    if (path === '/leads' && request.method === 'GET') {
      return handleGetLeads(request, env);
    }

    // Route: POST /email (or POST / for backwards compat) — send email
    if (request.method === 'POST' && (path === '/email' || path === '/')) {
      return handleSendEmail(request, env);
    }

    return jsonResponse({ error: 'Not found' }, 404, request);
  },
};

// ─── Lead Storage ───────────────────────────────────────────────────────────

async function handlePostLead(request, env) {
  // Verify API key
  const apiKey = request.headers.get('X-API-Key');
  if (!apiKey || apiKey !== env.LEAD_API_KEY) {
    return jsonResponse({ error: 'Unauthorized' }, 401, request);
  }

  try {
    const leadData = await request.json();

    if (!leadData.business_name) {
      return jsonResponse({ error: 'Missing business_name' }, 400, request);
    }

    // Add timestamp
    const timestamp = Date.now();
    leadData.timestamp = timestamp;
    leadData.id = `lead_${timestamp}`;

    // Get existing leads index
    const indexRaw = await env.LEAD_STORE.get('leads_index');
    let index = indexRaw ? JSON.parse(indexRaw) : [];

    // Add new lead at the front
    index.unshift(leadData.id);

    // Trim to MAX_LEADS — delete old ones from KV
    if (index.length > MAX_LEADS) {
      const removed = index.splice(MAX_LEADS);
      for (const oldId of removed) {
        await env.LEAD_STORE.delete(oldId);
      }
    }

    // Store lead data and updated index
    await env.LEAD_STORE.put(leadData.id, JSON.stringify(leadData));
    await env.LEAD_STORE.put('leads_index', JSON.stringify(index));

    return jsonResponse({ success: true, id: leadData.id }, 200, request);
  } catch (error) {
    console.error('Post lead error:', error);
    return jsonResponse({ error: 'Failed to store lead' }, 500, request);
  }
}

async function handleGetLeads(request, env) {
  try {
    const indexRaw = await env.LEAD_STORE.get('leads_index');
    const index = indexRaw ? JSON.parse(indexRaw) : [];

    // Fetch all leads in parallel
    const leads = await Promise.all(
      index.map(async (id) => {
        const raw = await env.LEAD_STORE.get(id);
        return raw ? JSON.parse(raw) : null;
      })
    );

    return jsonResponse({
      success: true,
      leads: leads.filter(Boolean),
      count: leads.filter(Boolean).length,
    }, 200, request);
  } catch (error) {
    console.error('Get leads error:', error);
    return jsonResponse({ error: 'Failed to retrieve leads' }, 500, request);
  }
}

// ─── Email Sending (existing) ───────────────────────────────────────────────

async function handleSendEmail(request, env) {
  // Check origin
  const origin = request.headers.get('Origin');
  if (origin && !ALLOWED_ORIGINS.includes(origin)) {
    return jsonResponse({ error: 'Origin not allowed' }, 403, request);
  }

  // Rate limiting by IP
  const clientIP = request.headers.get('CF-Connecting-IP') || 'unknown';
  if (isRateLimited(clientIP)) {
    return jsonResponse({ error: 'Rate limit exceeded. Try again later.' }, 429, request);
  }

  try {
    const body = await request.json();

    // Validate required fields
    const validation = validateInput(body);
    if (!validation.valid) {
      return jsonResponse({ error: validation.error }, 400, request);
    }

    const { to, reply_to, subject, message, business_name } = body;

    // Send email to business owner
    const resendResponse = await fetch('https://api.resend.com/emails', {
      method: 'POST',
      headers: {
        'Authorization': `Bearer ${env.RESEND_API_KEY}`,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        from: FROM_EMAIL,
        to: [to],
        reply_to: reply_to,
        subject: subject,
        html: buildEmailHTML(business_name, message),
        headers: {
          'X-Entity-Ref-ID': crypto.randomUUID(), // Prevent threading
        },
      }),
    });

    const resendData = await resendResponse.json();

    if (!resendResponse.ok) {
      console.error('Resend API error:', resendData);
      return jsonResponse({
        success: false,
        error: resendData.message || 'Failed to send email'
      }, 500, request);
    }

    // Send confirmation email to customer
    try {
      const confirmResponse = await fetch('https://api.resend.com/emails', {
        method: 'POST',
        headers: {
          'Authorization': `Bearer ${env.RESEND_API_KEY}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          from: FROM_EMAIL,
          to: [reply_to],
          reply_to: to,
          subject: `Thanks for contacting ${business_name}!`,
          html: buildConfirmationEmailHTML(business_name, message),
          headers: {
            'X-Entity-Ref-ID': crypto.randomUUID(),
          },
        }),
      });
      const confirmData = await confirmResponse.json();
      if (!confirmResponse.ok) {
        console.error('Confirmation email failed:', confirmData);
      }
    } catch (confirmError) {
      // Don't fail the whole request if confirmation email fails
      console.error('Failed to send confirmation email:', confirmError);
    }

    // Track rate limit
    trackRequest(clientIP);

    return jsonResponse({
      success: true,
      email_id: resendData.id
    }, 200, request);

  } catch (error) {
    console.error('Worker error:', error);
    return jsonResponse({
      success: false,
      error: 'Internal server error'
    }, 500, request);
  }
}

// ─── Helpers ────────────────────────────────────────────────────────────────

// Validate input fields
function validateInput(body) {
  const { to, reply_to, subject, message, business_name } = body;

  if (!to || !isValidEmail(to)) {
    return { valid: false, error: 'Invalid or missing "to" email address' };
  }
  if (!reply_to || !isValidEmail(reply_to)) {
    return { valid: false, error: 'Invalid or missing "reply_to" email address' };
  }
  if (!subject || subject.trim().length === 0) {
    return { valid: false, error: 'Missing "subject"' };
  }
  if (subject.length > 200) {
    return { valid: false, error: 'Subject too long (max 200 characters)' };
  }
  if (!message || message.trim().length === 0) {
    return { valid: false, error: 'Missing "message"' };
  }
  if (message.length > 10000) {
    return { valid: false, error: 'Message too long (max 10000 characters)' };
  }
  if (!business_name || business_name.trim().length === 0) {
    return { valid: false, error: 'Missing "business_name"' };
  }

  return { valid: true };
}

// Email validation regex
function isValidEmail(email) {
  const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
  return emailRegex.test(email);
}

// Build HTML email content for business owner
function buildEmailHTML(businessName, message) {
  // Escape HTML to prevent XSS in email
  const escapedName = escapeHtml(businessName);
  const escapedMessage = escapeHtml(message);

  return `
    <!DOCTYPE html>
    <html>
    <head>
      <meta charset="utf-8">
      <meta name="viewport" content="width=device-width, initial-scale=1.0">
    </head>
    <body style="margin: 0; padding: 0; font-family: Arial, sans-serif; background-color: #f4f4f4;">
      <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
        <div style="background-color: #ffffff; border-radius: 8px; padding: 30px; box-shadow: 0 2px 4px rgba(0,0,0,0.1);">
          <p style="color: #888; font-size: 12px; margin: 0 0 15px 0; padding-bottom: 15px; border-bottom: 1px solid #eee;">This email was generated by your website's contact form.</p>
          <h2 style="color: #333; margin-top: 0;">${escapedName}</h2>
          <div style="color: #555; line-height: 1.6;">
            ${escapedMessage.replace(/\n/g, '<br>')}
          </div>
          <p style="margin-top: 20px; padding: 15px; background-color: #e8f4fd; border-left: 4px solid #007bff; border-radius: 4px;">
            <strong>Want to respond?</strong><br>
            Simply reply to this email to send a message directly to the customer.
          </p>
        </div>
      </div>
    </body>
    </html>
  `;
}

// Build confirmation email for customer
function buildConfirmationEmailHTML(businessName, originalMessage) {
  const escapedName = escapeHtml(businessName);
  const escapedMessage = escapeHtml(originalMessage);

  return `
    <!DOCTYPE html>
    <html>
    <head>
      <meta charset="utf-8">
      <meta name="viewport" content="width=device-width, initial-scale=1.0">
    </head>
    <body style="margin: 0; padding: 0; font-family: Arial, sans-serif; background-color: #f4f4f4;">
      <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
        <div style="background-color: #ffffff; border-radius: 8px; padding: 30px; box-shadow: 0 2px 4px rgba(0,0,0,0.1);">
          <h2 style="color: #333; margin-top: 0;">Thanks for reaching out!</h2>
          <div style="color: #555; line-height: 1.6;">
            <p>We've received your message and will get back to you as soon as possible.</p>

            <div style="margin-top: 20px; padding: 15px; background-color: #f8f9fa; border-radius: 4px; border: 1px solid #e9ecef;">
              <strong style="color: #666;">Your message:</strong>
              <p style="margin: 10px 0 0 0; color: #333;">${escapedMessage.replace(/\n/g, '<br>')}</p>
            </div>

            <p style="margin-top: 20px; padding: 15px; background-color: #e8f4fd; border-left: 4px solid #007bff; border-radius: 4px;">
              <strong>Need to add something?</strong><br>
              Simply reply to this email and we'll receive your additional information.
            </p>

            <p style="margin-top: 20px;">Best regards,<br><strong>${escapedName}</strong></p>
          </div>
        </div>
      </div>
    </body>
    </html>
  `;
}

// Escape HTML special characters
function escapeHtml(text) {
  const map = {
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#039;',
  };
  return text.replace(/[&<>"']/g, char => map[char]);
}

// Rate limiting functions
function isRateLimited(ip) {
  const now = Date.now();
  const record = rateLimitMap.get(ip);

  if (!record) return false;

  // Clean old entries
  if (now - record.windowStart > RATE_LIMIT_WINDOW) {
    rateLimitMap.delete(ip);
    return false;
  }

  return record.count >= RATE_LIMIT_MAX;
}

function trackRequest(ip) {
  const now = Date.now();
  const record = rateLimitMap.get(ip);

  if (!record || now - record.windowStart > RATE_LIMIT_WINDOW) {
    rateLimitMap.set(ip, { windowStart: now, count: 1 });
  } else {
    record.count++;
  }
}

// CORS handling
function handleCORS(request) {
  const origin = request.headers.get('Origin');
  const allowedOrigin = ALLOWED_ORIGINS.includes(origin) ? origin : ALLOWED_ORIGINS[0];

  return new Response(null, {
    status: 204,
    headers: {
      'Access-Control-Allow-Origin': allowedOrigin,
      'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
      'Access-Control-Allow-Headers': 'Content-Type, X-API-Key',
      'Access-Control-Max-Age': '86400',
    },
  });
}

// JSON response helper
function jsonResponse(data, status, request) {
  const origin = request?.headers?.get('Origin');
  const allowedOrigin = ALLOWED_ORIGINS.includes(origin) ? origin : ALLOWED_ORIGINS[0];

  return new Response(JSON.stringify(data), {
    status,
    headers: {
      'Content-Type': 'application/json',
      'Access-Control-Allow-Origin': allowedOrigin,
    },
  });
}
