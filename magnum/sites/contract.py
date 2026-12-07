"""What every site template has to honor.

One place for the rules so the generator prompt, the validator and the renderer
can't drift apart.
"""

REQUIRED_VARIABLES = ("business_name", "city", "phone")
REQUIRED_SECTION_IDS = ("hero", "services", "contact")
CONTACT_FORM_ID = "contactForm"
CONTACT_FIELDS = ("name", "email", "message")  # phone and service are optional

TEMPLATE_CONTRACT = """\
The template is ONE self-contained Jinja2 file (index.html): inline <style>, inline
<script>, no build step, no external JS frameworks. Google Fonts links are fine.

Required variables (must appear):
  {{ business_name }}   the business name, the largest text in the hero
  {{ city }}            "Sacramento, CA"
  {{ phone }}           display format, e.g. "(916) 555-0142"

Required section ids (must appear): id="hero", id="services", id="contact"

Optional variables (always wrap in {% if %} because any can be empty):
  {{ phone_digits }}    for tel: links, e.g. <a href="tel:{{ phone_digits }}">
  {{ address }}         street address
  {{ rating }}          Google rating, float 1-5
  {{ review_count }}    number of Google reviews
  {{ maps_url }}        link to the Google Maps listing
  {{ description }}     short business description
  {{ categories }}      list of strings, e.g. ["Plumber", "Drain cleaning"]
  {{ hours }}           dict in weekday order, e.g. {"Monday": "7 AM to 6 PM"}
  {{ is_24_7 }}         true only if the business is really open 24/7
  {{ photos }}          list of image URLs of the real business (0 to 6)
  {{ reviews }}         list of real reviews, each with .name, .rating (int 1-5), .text

Rules:
  - Use only the variables listed above. If you need a helper, define it with
    {% set %} at the top level of the file, never inside {% if %} or {% for %}.
  - Never claim "24/7", "24 hours" or "around the clock" outside {% if is_24_7 %}.
  - Never invent facts about the business: no years in business, license numbers,
    team names, awards or customer counts. Only say what the variables say.
  - If photos is empty the page must still look finished (use stock imagery or
    drop the gallery). Same for reviews and hours.
  - Contact form: <form id="contactForm"> with inputs named name, email, phone,
    service, message, and an empty <div id="formStatus"></div> for the result
    text. Do not write submit JavaScript, Magnum injects the handler.
  - No logo icon in the navbar, the business name as text is the logo.
  - Must be responsive down to 360px wide.
  - Theme through CSS variables --primary-color, --secondary-color, --accent-color.
"""
