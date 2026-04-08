# Plumber Website Template - Editor Guidelines

This is a **Jinja2 template** for generating Plumber business websites. When editing, you MUST follow these rules.

## CRITICAL - DO NOT BREAK THESE REQUIREMENTS

### Required Jinja2 Variables (MUST remain in the template)
These variables are replaced with real business data when rendering:

- `{{ business_name }}` - The business name
- `{{ city }}` - The city location
- `{{ phone }}` - Phone number (display format)

### Required Section IDs (MUST remain in the HTML)
These IDs are used for navigation and structure:

- `id="hero"` - Hero section
- `id="services"` - Services section
- `id="contact"` - Contact section

## Optional Variables You Can Use

These are available but not required:

### From lead data:
- `{{ phone_formatted }}` - Phone for tel: links (digits only)
- `{{ address }}` - Street address
- `{{ rating }}` - Star rating (1-5)
- `{{ review_count }}` - Number of Google reviews
- `{{ google_maps_url }}` - Link to Google Maps

### From Google Maps enrichment:
- `{{ website }}` - Business website URL
- `{{ description }}` - Business description
- `{{ categories }}` - List of business categories
- `{{ hours }}` - Business hours dict (e.g., `{"Monday": "8AM-5PM"}`)
- `{{ is_24_7 }}` - Boolean, true if business operates 24/7 (based on scraped hours)
- `{{ photos }}` - List of up to 6 photo objects, each with `local_path` attribute (photos that relate to the business - we don't know exactly what they show, so keep text in the section about them general)
- `{{ has_photos }}` - Boolean, true if photos available
- `{{ reviews }}` - List of 3 real customer review objects, each with:
  - `name` - Reviewer's name
  - `rating` - Star rating (integer 1-5)
  - `text` - Review text

### Using Conditionals
Wrap optional variables in conditionals:
```jinja2
{% if description %}
  <p>{{ description }}</p>
{% endif %}

{% if has_photos %}
  {% for photo in photos %}
    <img src="{{ photo.local_path }}" alt="Business photo">
  {% endfor %}
{% endif %}

{% if hours %}
  {% for day, time in hours.items() %}
    <p>{{ day }}: {{ time }}</p>
  {% endfor %}
{% endif %}

{% if is_24_7 %}
  <p>24/7 Emergency Service Available</p>
{% endif %}
```

### IMPORTANT: 24/7 References
Any reference to "24/7", "24 hours", "around the clock", or similar MUST be conditional:
```jinja2
{% if is_24_7 %}24/7 Emergency Service{% endif %}
```
NOT all businesses are open 24/7 - hardcoding this would be inaccurate.

### Real Customer Reviews Section
If including a reviews section, use this pattern with dynamic star ratings:
```jinja2
{% if reviews and reviews|length > 0 %}
{% for review in reviews %}
<div class="testimonial-card">
    <div class="testimonial-stars">
        {% for i in range(review.rating|int) %}<span>★</span>{% endfor %}{% for i in range(5 - review.rating|int) %}<span style="opacity: 0.3;">★</span>{% endfor %}
    </div>
    <p class="testimonial-text">{{ review.text }}</p>
    <div class="testimonial-author">
        <div class="testimonial-avatar">{{ review.name[:2]|upper }}</div>
        <div class="testimonial-name">{{ review.name }}</div>
    </div>
</div>
{% endfor %}
{% else %}
<!-- Fallback placeholder reviews -->
{% endif %}
```

## CSS Requirements

The template should use these CSS variables for theming:
- `--primary-color`
- `--secondary-color`
- `--accent-color`

## What You CAN Do

- Improve visual design and aesthetics
- Add new sections (testimonials, gallery, FAQ, etc.)
- Change colors, fonts, spacing, layout
- Add animations and transitions
- Improve mobile responsiveness
- Add more optional Jinja2 variables from the list above

## What You CANNOT Do

- Remove required variables (`business_name`, `city`, `phone`)
- Remove required section IDs (`hero`, `services`, `contact`)
- Break the Jinja2 syntax
- Remove the CSS color variables

## Notes for Variants

If the user asks you to "write a note for the variants" or similar, read and write to the file called `noteForVariants.txt` in this directory. This file is used to pass instructions or context to the AI agents that generate variant templates from this master template.
