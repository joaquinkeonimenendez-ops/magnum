# Martial Arts Website Template - Editor Guidelines

This is a **Jinja2 template** for generating Martial Arts business websites. When editing, you MUST follow these rules.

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
- `{{ photos }}` - List of up to 6 photo objects with `local_path` attribute
- `{{ has_photos }}` - Boolean, true if photos available

### Using Conditionals
Wrap optional variables in conditionals:
```jinja2
{% if description %}
  <p>{{ description }}</p>
{% endif %}

{% if has_photos %}
  {% for photo in photos %}
    <img src="{{ photo.local_path }}" alt="Work photo">
  {% endfor %}
{% endif %}

{% if hours %}
  {% for day, time in hours.items() %}
    <p>{{ day }}: {{ time }}</p>
  {% endfor %}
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
