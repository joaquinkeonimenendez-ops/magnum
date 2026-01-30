"""Claude Code agent runner for generating templates and variants."""

import subprocess
import logging
import re
from pathlib import Path
from typing import Optional, List, Tuple

from .process_manager import run_claude_with_tracking

logger = logging.getLogger(__name__)


# Required Jinja2 variables that must be present in templates
REQUIRED_JINJA_VARS = [
    "{{ business_name }}",
    "{{ city }}",
    "{{ phone }}",
]

# Required section IDs for template structure
REQUIRED_SECTION_IDS = [
    "hero",
    "services",
    "contact",
]

# Path to shared contact form handler JS (relative to templates dir)
CONTACT_FORM_HANDLER_PATH = "_shared/contact-form-handler.js"


def run_claude_agent(
    prompt: str,
    working_dir: Path,
    timeout: int = 600,
) -> Tuple[bool, str]:
    """
    Run Claude Code agent with the given prompt.

    Args:
        prompt: The prompt to send to Claude
        working_dir: Directory to run the command in
        timeout: Maximum time in seconds (default 10 minutes)

    Returns:
        Tuple of (success: bool, output: str)
    """
    try:
        # Ensure working directory exists
        working_dir.mkdir(parents=True, exist_ok=True)

        logger.info(f"Running Claude in {working_dir}")

        # Run Claude headless with cwd parameter for thread safety
        # Escape double quotes in prompt for shell
        escaped_prompt = prompt.replace('"', '\\"')
        cmd = f'claude --dangerously-skip-permissions --print --model claude-opus-4-20250514 -p "{escaped_prompt}"'

        result = run_claude_with_tracking(
            cmd=cmd,
            cwd=str(working_dir),
            timeout=timeout,
            context=working_dir.name,
        )

        if result.returncode == 0:
            # Check if index.html was created
            index_html = working_dir / "index.html"
            if index_html.exists():
                return True, result.stdout
            else:
                return False, "No index.html created"
        else:
            return False, result.stderr or f"Exit code {result.returncode}"

    except subprocess.TimeoutExpired:
        logger.error(f"Claude agent timed out after {timeout}s")
        return False, f"Timeout after {timeout} seconds"
    except Exception as e:
        logger.error(f"Error running Claude agent: {e}")
        return False, str(e)


def validate_template(folder_path: Path) -> Tuple[bool, List[str]]:
    """
    Validate a generated template has required Jinja2 variables and sections.

    Args:
        folder_path: Path to the template folder

    Returns:
        Tuple of (is_valid: bool, errors: List[str])
    """
    from jinja2 import Environment, BaseLoader, TemplateSyntaxError

    errors = []

    # Find HTML/J2 files - check for both .html and .html.j2
    html_files = (
        list(folder_path.glob("*.html")) +
        list(folder_path.glob("*.html.j2")) +
        list(folder_path.glob("**/*.html")) +
        list(folder_path.glob("**/*.html.j2"))
    )
    if not html_files:
        errors.append("No HTML or J2 files found in template")
        return False, errors

    # Check for index file - could be index.html or index.html.j2
    index_html = folder_path / "index.html"
    index_j2 = folder_path / "index.html.j2"

    if index_html.exists():
        index_file = index_html
    elif index_j2.exists():
        index_file = index_j2
    else:
        errors.append("index.html or index.html.j2 not found")
        return False, errors

    try:
        content = index_file.read_text(encoding='utf-8')
    except Exception as e:
        errors.append(f"Cannot read {index_file.name}: {e}")
        return False, errors

    # Validate Jinja2 syntax by attempting to parse the template
    try:
        env = Environment(loader=BaseLoader())
        env.parse(content)
    except TemplateSyntaxError as e:
        errors.append(f"Jinja2 syntax error: {e.message} (line {e.lineno})")

    # Check for common Django-style syntax errors (wrong filter syntax)
    # Catches {{ var|filter:value }} in expressions
    django_filter_pattern = r'\{\{[^}]*\|[a-z_]+:[^}]*\}\}'
    if re.search(django_filter_pattern, content):
        errors.append("Invalid filter syntax detected (use 'default(value)' not 'default:value')")

    # Catches {% for x in items|slice:":6" %} in statement blocks
    django_slice_pattern = r'\{%[^%]*\|slice:[^%]*%\}'
    if re.search(django_slice_pattern, content):
        errors.append("Invalid slice syntax detected (use 'items[:6]' not 'items|slice:\":6\"')")

    # Check for required Jinja2 variables
    for var in REQUIRED_JINJA_VARS:
        # Look for the variable with flexible whitespace
        var_pattern = var.replace("{{ ", r"\{\{\s*").replace(" }}", r"\s*\}\}")
        if not re.search(var_pattern, content):
            errors.append(f"Missing required variable: {var}")

    # Check for required section IDs
    for section_id in REQUIRED_SECTION_IDS:
        if f'id="{section_id}"' not in content and f"id='{section_id}'" not in content:
            errors.append(f"Missing required section id: {section_id}")

    is_valid = len(errors) == 0
    return is_valid, errors


def get_master_template_prompt(business_type: str) -> str:
    """
    Get the prompt for generating a master template.

    Args:
        business_type: The type of business (e.g., "plumber", "electrician")

    Returns:
        The prompt string
    """
    display_name = business_type.replace("_", " ").title()

    return f"""Create a visually stunning, professional, responsive HTML website template for a {display_name} business.

BUSINESS CONTEXT:
This is a template for {display_name} businesses. Your design choices (colors, typography, imagery) should match the vibe and professionalism expected in this industry.

RESEARCH FIRST - THIS IS CRITICAL:

Step 1 (PRIMARY): Search for "{display_name} website design best practices" or "best {display_name} website examples" to find articles about what makes a great {display_name} website.

Step 2 (SECONDARY): Search "{display_name}s near me" or "{display_name} in Los Angeles" and VISIT 2-3 actual business websites (like "Mike's {display_name} Service" or "ABC {display_name}") to see real-world examples of layouts, sections, and features.

IMPORTANT: If you cannot find good design practice articles in Step 1, then Step 2 becomes your PRIMARY research - visit more real business websites instead.

Always do BOTH steps if possible. Use insights from design articles AND real business websites to inform your template.

VISUAL DESIGN PRIORITY:
- Make this template VISUALLY APPEALING - it needs to impress business owners at first glance
- Use a LARGE hero image or background that fills the viewport
- Include high-quality placeholder images throughout (services, about section, gallery)

PLACEHOLDER IMAGES - CRITICAL:
- DO NOT guess or make up image URLs - they will 404
- For EVERY image you add, use WebFetch to verify the URL actually returns an image (HTTP 200)
- If WebFetch fails, TRY A DIFFERENT IMAGE URL and verify again - keep trying until you find one that works
- If you cannot find a working image for a non-hero section after 3 attempts, DELETE THAT SECTION entirely
- Common sources: Unsplash (https://images.unsplash.com/photo-[ID]?w=1200), Picsum (https://picsum.photos/1200/800)
- DO NOT include any image URL unless verified with WebFetch

HERO IMAGE - THIS IS MANDATORY:
The hero background image is REQUIRED - keep trying until you find a working hero image. This is non-negotiable.

The hero image MUST show {display_name} work. Not generic. Not abstract. Someone should look at ONLY the hero image and immediately think "this is a {display_name} website".

GOOD hero images for {display_name}:
- A {display_name} actively doing their job
- {display_name} tools and equipment in use
- Completed {display_name} projects/work
- Close-up of {display_name}-specific materials or fixtures

BAD hero images (DO NOT USE):
- Handshakes, office buildings, people in suits
- Random smiling people, abstract patterns
- Generic "business" or "professional" stock photos
- Anything where you can't tell it's {display_name}-related

Search Unsplash with specific terms: "{display_name}", "{display_name} work", "{display_name} tools", "{display_name} repair"
If you can't find a clearly relevant image after 5 tries, use a solid color gradient instead of a wrong image.

OTHER VISUAL DESIGN:
- Modern, clean aesthetic with plenty of whitespace
- Eye-catching call-to-action buttons
- Professional color scheme that conveys trust and expertise
- The BUSINESS NAME ({{{{ business_name }}}}) should be the prominent, large headline text in the hero section - this is what catches the eye first
- NO LOGO ICONS in the navbar - just use the business name as text. Generated logo icons look generic and unprofessional. Text-only navbar is cleaner.

REQUIRED SECTIONS (use these exact IDs):
- id="hero" - FULL-WIDTH hero section with large background image, business name, tagline, and prominent call-to-action
- id="services" - Services section with icons or images for each service
- id="about" - About section, ideally with an image
- id="contact" - Contact information section (if you include a form, see requirements below)

DO NOT OBSTRUCT THE HERO BACKGROUND IMAGE:
- NEVER add a solid background or background-color to #hero - this completely blocks the image
- NEVER add opacity to .hero-bg img - the image must remain at full opacity
- Keep .hero-overlay opacity reasonable (max 0.7-0.8) so the background image shows through
- The overlay is for text readability, not for hiding the image

WORKING CONTACT FORM - IF YOU INCLUDE A CONTACT FORM:
If you decide to include a contact form, it MUST actually work. Follow these steps exactly:

1. Read the file "../../_shared/contact-form-handler.js" (relative to this directory)
2. Copy the ENTIRE JavaScript code and paste it inside a <script> tag before </body> - do NOT use <script src="...">, the code must be INLINE in index.html

REQUIRED FORM STRUCTURE:
The form element MUST have these attributes:
- id="contactForm" (required - the JS looks for this ID)
- data-api-url="https://magnum-email-api.joaquinkeonimenendez.workers.dev" (required - the email API endpoint)
- data-business-name="{{{{ business_name }}}}" (optional - defaults to page title)

REQUIRED FORM FIELDS (use these exact name attributes):
- name="name" (customer's name) - REQUIRED
- name="email" (customer's email) - REQUIRED
- name="message" (customer's message) - REQUIRED
- name="phone" (customer's phone) - optional
- name="service" (service type dropdown/select) - optional

FORM STATUS ELEMENT:
Add an element with id="formStatus" somewhere near the form to show success/error messages:
<div id="formStatus" class="form-status"></div>

Add CSS for the status element:
.form-status {{ display: none; padding: 1rem; border-radius: 8px; margin-top: 1rem; }}
.form-status.success {{ display: block; background: #d4edda; color: #155724; border: 1px solid #c3e6cb; }}
.form-status.error {{ display: block; background: #f8d7da; color: #721c24; border: 1px solid #f5c6cb; }}

EXAMPLE FORM STRUCTURE:
<form id="contactForm" data-api-url="https://magnum-email-api.joaquinkeonimenendez.workers.dev" data-business-name="{{{{ business_name }}}}">
    <input type="text" name="name" placeholder="Your Name" required>
    <input type="email" name="email" placeholder="Your Email" required>
    <input type="tel" name="phone" placeholder="Your Phone">
    <select name="service">
        <option value="">Select a Service</option>
        <option value="Emergency Repair">Emergency Repair</option>
        <option value="Installation">Installation</option>
        <option value="Maintenance">Maintenance</option>
    </select>
    <textarea name="message" placeholder="How can we help?" required></textarea>
    <button type="submit">Send Message</button>
</form>
<div id="formStatus" class="form-status"></div>

AVAILABLE Jinja2 template variables (use EXACTLY as shown):

Required variables:
- {{{{ business_name }}}} - The business name
- {{{{ city }}}} - The city location
- {{{{ phone }}}} - Phone number (display format)
- {{{{ phone_formatted }}}} - Phone number for tel: links (digits only)

Optional variables from lead data:
- {{{{ address }}}} - Street address
- {{{{ rating }}}} - Star rating (1-5)
- {{{{ review_count }}}} - Number of Google reviews
- {{{{ google_maps_url }}}} - Link to Google Maps listing

Optional variables from Google Maps enrichment:
- {{{{ website }}}} - Business website URL
- {{{{ description }}}} - Business description (up to 500 chars)
- {{{{ categories }}}} - List of business categories (e.g., ["Plumber", "Emergency Service"])
- {{{{ hours }}}} - Business hours dict (e.g., {{"Monday": "8AM-5PM", "Tuesday": "8AM-5PM", ...}})
- {{{{ is_24_7 }}}} - Boolean, true if business operates 24/7 (based on scraped hours showing "Open 24 hours" every day)
- {{{{ photos }}}} - List of up to 6 photo objects, each with 'local_path' attribute (photos that relate to the business - we don't know exactly what they show, so keep text in the section about them general)
- {{{{ has_photos }}}} - Boolean, true if photos are available
- {{{{ reviews }}}} - List of exactly 3 real customer review objects from Google Maps, each with:
  - 'name' - Reviewer's name (string)
  - 'rating' - Star rating (integer 1-5)
  - 'text' - Review text (string)

IMPORTANT - 24/7 REFERENCES:
If you include ANY reference to "24/7", "24 hours", "around the clock", or similar 24-hour availability messaging, it MUST be wrapped in a conditional:
{{% if is_24_7 %}}24/7 Emergency Service{{% endif %}}
NOT all businesses are open 24/7, so hardcoding this text would be inaccurate for many businesses.

Use Jinja2 conditionals for optional fields, e.g.:
{{% if description %}}{{{{ description }}}}{{% endif %}}
{{% if has_photos %}}{{% for photo in photos %}}<img src="{{{{ photo.local_path }}}}">{{% endfor %}}{{% endif %}}

⚠️ JINJA2 SYNTAX - CRITICAL (WILL FAIL VALIDATION IF WRONG) ⚠️
This template uses JINJA2, NOT Django. Using Django syntax will cause the template to FAIL.

WRONG (Django - will FAIL validation):
- {{{{ value|default:fallback }}}}
- {{{{ items|slice:":6" }}}}
- Any colon after a pipe character (|filter:value) is WRONG

CORRECT (Jinja2):
- {{{{ value|default(fallback) }}}}
- {{{{ items[:6] }}}}
- Filters use parentheses, slicing uses Python syntax

Common filters: default(value), upper, lower, title, length
- Example: {{{{ phone_formatted|default(phone) }}}} is CORRECT
- Example: {{{{ phone_formatted|default:phone }}}} is WRONG and will cause errors
- Example: {{% for photo in photos[:6] %}} is CORRECT
- Example: {{% for photo in photos|slice:":6" %}} is WRONG and will cause errors

Double-check ALL filter usage before finishing!

REQUIRED CSS (inline in <style> tag):
- Use CSS variables: --primary-color, --secondary-color, --accent-color
- Mobile-responsive using flexbox/grid
- Sticky header with navigation
- Professional footer with contact info
- Smooth hover effects and transitions
- Modern typography (use Google Fonts)

IMPORTANT: Make sure no elements overlap or cover each other. If using a fixed/sticky navbar, add appropriate padding-top to the body or main content so the navbar doesn't cover the hero section or other elements.

ADDITIONAL FEATURES:
Based on your research of real {display_name} websites, add sections that would be valuable:
- Service area coverage
- Emergency services callout
- Photo gallery showcasing work
- Trust badges and certifications
- FAQ section

REAL CUSTOMER REVIEWS SECTION (HIGHLY RECOMMENDED):
Include a testimonials/reviews section that displays REAL customer reviews from Google Maps.
This section is optional but highly recommended - it builds trust with real social proof.
If you include a reviews section, you MUST use this exact Jinja2 pattern:

{{% if reviews and reviews|length > 0 %}}
{{{{# Real reviews from Google Maps #}}}}
{{% for review in reviews %}}
<div class="testimonial-card">
    <div class="testimonial-stars">
        {{% for i in range(review.rating|int) %}}<span>★</span>{{% endfor %}}{{% for i in range(5 - review.rating|int) %}}<span style="opacity: 0.3;">★</span>{{% endfor %}}
    </div>
    <p class="testimonial-text">{{{{ review.text }}}}</p>
    <div class="testimonial-author">
        <div class="testimonial-avatar">{{{{ review.name[:2]|upper }}}}</div>
        <div class="testimonial-name">{{{{ review.name }}}}</div>
    </div>
</div>
{{% endfor %}}
{{% else %}}
{{{{# Fallback placeholder reviews when no real reviews available #}}}}
<!-- Add 3 placeholder testimonial cards here with generic positive reviews -->
{{% endif %}}

The star rating loop dynamically shows filled stars (★) for the rating and faded stars for the remainder.
Always include a fallback with 3 placeholder reviews in case real reviews aren't available.

OUTPUT: Create a single file named index.html (NOT index.html.j2 - must be .html extension).
The template should be visually impressive enough to make a local {display_name} business owner say "I want that website!"
"""


def get_agents_md_content(business_type: str) -> str:
    """
    Get the AGENTS.md content for Codex to understand the template requirements.
    """
    display_name = business_type.replace("_", " ").title()

    return f"""# {display_name} Website Template - Editor Guidelines

This is a **Jinja2 template** for generating {display_name} business websites. When editing, you MUST follow these rules.

## CRITICAL - DO NOT BREAK THESE REQUIREMENTS

### Required Jinja2 Variables (MUST remain in the template)
These variables are replaced with real business data when rendering:

- `{{{{ business_name }}}}` - The business name
- `{{{{ city }}}}` - The city location
- `{{{{ phone }}}}` - Phone number (display format)

### Required Section IDs (MUST remain in the HTML)
These IDs are used for navigation and structure:

- `id="hero"` - Hero section
- `id="services"` - Services section
- `id="contact"` - Contact section

## Optional Variables You Can Use

These are available but not required:

### From lead data:
- `{{{{ phone_formatted }}}}` - Phone for tel: links (digits only)
- `{{{{ address }}}}` - Street address
- `{{{{ rating }}}}` - Star rating (1-5)
- `{{{{ review_count }}}}` - Number of Google reviews
- `{{{{ google_maps_url }}}}` - Link to Google Maps

### From Google Maps enrichment:
- `{{{{ website }}}}` - Business website URL
- `{{{{ description }}}}` - Business description
- `{{{{ categories }}}}` - List of business categories
- `{{{{ hours }}}}` - Business hours dict (e.g., `{{"Monday": "8AM-5PM"}}`)
- `{{{{ is_24_7 }}}}` - Boolean, true if business operates 24/7 (based on scraped hours)
- `{{{{ photos }}}}` - List of up to 6 photo objects, each with `local_path` attribute (photos that relate to the business - we don't know exactly what they show, so keep text in the section about them general)
- `{{{{ has_photos }}}}` - Boolean, true if photos available
- `{{{{ reviews }}}}` - List of 3 real customer review objects, each with:
  - `name` - Reviewer's name
  - `rating` - Star rating (integer 1-5)
  - `text` - Review text

### Using Conditionals
Wrap optional variables in conditionals:
```jinja2
{{% if description %}}
  <p>{{{{ description }}}}</p>
{{% endif %}}

{{% if has_photos %}}
  {{% for photo in photos %}}
    <img src="{{{{ photo.local_path }}}}" alt="Business photo">
  {{% endfor %}}
{{% endif %}}

{{% if hours %}}
  {{% for day, time in hours.items() %}}
    <p>{{{{ day }}}}: {{{{ time }}}}</p>
  {{% endfor %}}
{{% endif %}}

{{% if is_24_7 %}}
  <p>24/7 Emergency Service Available</p>
{{% endif %}}
```

### IMPORTANT: 24/7 References
Any reference to "24/7", "24 hours", "around the clock", or similar MUST be conditional:
```jinja2
{{% if is_24_7 %}}24/7 Emergency Service{{% endif %}}
```
NOT all businesses are open 24/7 - hardcoding this would be inaccurate.

### Real Customer Reviews Section
If including a reviews section, use this pattern with dynamic star ratings:
```jinja2
{{% if reviews and reviews|length > 0 %}}
{{% for review in reviews %}}
<div class="testimonial-card">
    <div class="testimonial-stars">
        {{% for i in range(review.rating|int) %}}<span>★</span>{{% endfor %}}{{% for i in range(5 - review.rating|int) %}}<span style="opacity: 0.3;">★</span>{{% endfor %}}
    </div>
    <p class="testimonial-text">{{{{ review.text }}}}</p>
    <div class="testimonial-author">
        <div class="testimonial-avatar">{{{{ review.name[:2]|upper }}}}</div>
        <div class="testimonial-name">{{{{ review.name }}}}</div>
    </div>
</div>
{{% endfor %}}
{{% else %}}
<!-- Fallback placeholder reviews -->
{{% endif %}}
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
"""


def get_prompt_file_path(master_dir: Path) -> Path:
    """Get the path to the prompt file for a business type."""
    return master_dir / "PROMPT.txt"


def ensure_prompt_file(business_type: str, master_dir: Path) -> Path:
    """
    Ensure a prompt file exists for the business type.

    Creates one from the default template if it doesn't exist.

    Returns:
        Path to the prompt file
    """
    prompt_path = get_prompt_file_path(master_dir)

    if not prompt_path.exists():
        # Create from default template
        default_prompt = get_master_template_prompt(business_type)
        prompt_path.write_text(default_prompt, encoding='utf-8')

    return prompt_path


def read_prompt_file(master_dir: Path) -> str:
    """Read the prompt from the prompt file."""
    prompt_path = get_prompt_file_path(master_dir)
    return prompt_path.read_text(encoding='utf-8')


def generate_master_template_manual(
    business_type: str,
    output_dir: Path,
) -> Tuple[Path, str]:
    """
    Prepare for manual master template generation.

    Creates the directory and returns the prompt for the user to run manually.

    Args:
        business_type: The type of business (e.g., "plumber", "electrician")
        output_dir: Directory to generate the template in

    Returns:
        Tuple of (master_dir: Path, prompt: str)
    """
    master_dir = output_dir / business_type / "_master"
    master_dir.mkdir(parents=True, exist_ok=True)

    # Ensure prompt file exists (creates from default if needed)
    ensure_prompt_file(business_type, master_dir)

    # Read prompt from file
    prompt = read_prompt_file(master_dir)

    # NOTE: AGENTS.md is created AFTER template generation in setup.py
    # to avoid interfering with the generation agent

    return master_dir, prompt


def generate_master_template(
    business_type: str,
    output_dir: Path,
    max_retries: int = 3,
) -> Tuple[bool, Path, str]:
    """
    Generate a master template for a business type using Claude.

    NOTE: This function now uses manual mode - it will display the prompt
    and directory for the user to run Claude manually.

    Args:
        business_type: The type of business (e.g., "plumber", "electrician")
        output_dir: Directory to generate the template in
        max_retries: Maximum number of retry attempts (ignored in manual mode)

    Returns:
        Tuple of (success: bool, template_path: Path, message: str)
    """
    master_dir, prompt = generate_master_template_manual(business_type, output_dir)

    # In manual mode, we just return the path - validation happens separately
    return True, master_dir, "Manual mode - run Claude in the directory shown"


def generate_variant(
    business_type: str,
    master_dir: Path,
    output_dir: Path,
    variant_name: str,
) -> Tuple[bool, Path, str]:
    """
    Generate a style variant from a master template.

    Args:
        business_type: The type of business
        master_dir: Path to the master template directory
        output_dir: Base directory for variants
        variant_name: Name for this variant (e.g., "variant_1")

    Returns:
        Tuple of (success: bool, variant_path: Path, message: str)
    """
    import shutil

    variant_dir = output_dir / business_type / variant_name
    variant_dir.mkdir(parents=True, exist_ok=True)

    # Copy only the index.html from master to variant (not AGENTS.md or PROMPT.txt)
    master_index = master_dir / "index.html"
    if not master_index.exists():
        return False, variant_dir, "Master template index.html not found"

    shutil.copy2(master_index, variant_dir / "index.html")

    # Also copy style.css if it exists
    master_css = master_dir / "style.css"
    if master_css.exists():
        shutil.copy2(master_css, variant_dir / "style.css")

    # Copy noteForVariants.txt if it exists
    master_note = master_dir / "noteForVariants.txt"
    if master_note.exists():
        shutil.copy2(master_note, variant_dir / "noteForVariants.txt")

    display_name = business_type.replace("_", " ").title()

    prompt = f"""Transform this {display_name} website template into a visually distinct variant.

📝 IMPORTANT: Check if there is a file called "noteForVariants.txt" in this directory. If it exists, read it first - it contains important notes from the template creator about mistakes to avoid.

⚠️ CRITICAL - VIBES MUST MATCH THE INDUSTRY ⚠️
This is a {display_name} website. The colors, fonts, and overall aesthetic MUST feel like a {display_name} business.

Think: What vibes do real {display_name} websites give off? Match that feeling.

Your design will be REJECTED if the vibes don't match what a {display_name} business would actually use.
YOUR TASK:
Transform index.html into a COMPLETELY DIFFERENT website. This should look like it was built by a different designer, not just restyled.

CRITICAL - UNDERSTANDING THE VARIANT SYSTEM:
This SAME PROMPT is being run MANY times to generate MANY different variants (20+ variants total).
The goal is for EACH variant to look completely unique - not just different from the master, but different from ALL other variants.

This means: DO NOT just pick the "obvious opposite" of the master template's choices!
For example, if the master has a horizontal navbar, DON'T automatically choose a vertical/sidebar navbar - because every other variant will make that same "obvious" choice, resulting in ALL variants having vertical navbars (which defeats the purpose).

Instead, think CREATIVELY and RANDOMLY about each design decision:
- Navigation: Could be horizontal, vertical sidebar, hamburger menu, centered logo with split nav, sticky bottom nav, transparent overlay, etc. Pick one AT RANDOM, not just "the opposite of master"
- Layout: Could be single column, two column, asymmetric, card-based, full-width sections, boxed content, etc.
- Hero style: Could be full-screen image, split (image + text), video background, gradient only, illustrated, minimal text-focused, etc.
- Color approach: Could be monochromatic, complementary, bold/vibrant, muted/professional, dark mode, light and airy, etc.

The key insight: If you think "I'll use X because it's different from the master" - STOP. Every other variant is thinking the same thing. Instead, pick from the FULL RANGE of possibilities as if you're designing from scratch.

Make DRAMATIC changes to everything:
- Color scheme: Completely different palette and mood
- Typography: Different font families, sizes, and text styling
- Hero image: Must be different (see requirements below)
- Layout: Rearrange sections, change the order of elements, restructure the page flow
- Section designs: Redesign how each section looks - different card styles, grid layouts, spacing
- Navigation: Different nav style - but remember, don't just pick "opposite of master" (see above)
- Visual elements: Different button shapes, icon styles, decorative elements
- Text content: Rephrase ALL static headings, taglines, and body text (keep the same meaning, just different wording). Do NOT modify the Jinja2 template variables like {{ business_name }} - only rephrase the static text around them.

Be creative and bold. The goal is that two business owners would NEVER recognize these as the same template, AND that any two variants would look completely different from each other.

HERO SECTION REQUIREMENTS:
- The hero section MUST prominently display {{{{ business_name }}}} - do NOT move it elsewhere
- You MUST replace the current hero background image with a DIFFERENT relevant placeholder image

HERO IMAGE RELEVANCE - THIS IS CRITICAL:
The hero image MUST show {display_name} work. Not generic. Not abstract. Someone should look at ONLY the hero image and immediately think "this is a {display_name} website".

GOOD hero images for {display_name}:
- A {display_name} actively doing their job
- {display_name} tools and equipment in use
- Completed {display_name} projects/work
- Close-up of {display_name}-specific materials or fixtures

BAD hero images (DO NOT USE):
- Handshakes, office buildings, people in suits
- Random smiling people, abstract patterns
- Generic "business" or "professional" stock photos
- Anything where you can't tell it's {display_name}-related

Search Unsplash with specific terms: "{display_name}", "{display_name} work", "{display_name} tools", "{display_name} repair"
If you can't find a clearly relevant image after 3 tries, use a solid color gradient instead of a wrong image.

- The hero background image MUST be clearly visible - this is critical for visual impact
- DO NOT hallucinate or guess image URLs - use WebFetch to verify the image actually loads (HTTP 200)
- If the image fails to load, try a different URL until you find one that works
- Common sources: Unsplash (https://images.unsplash.com/photo-[ID]?w=1920), Picsum (https://picsum.photos/1920/1080)

DO NOT OBSTRUCT THE HERO BACKGROUND IMAGE:
- NEVER add a solid background or background-color to #hero - this completely blocks the image
- NEVER add opacity to .hero-bg img - the image must remain at full opacity
- Keep .hero-overlay opacity reasonable (max 0.7-0.8) so the background image shows through
- The overlay is for text readability, not for hiding the image

REQUIRED - DO NOT REMOVE:
These Jinja2 variables MUST remain in the template:
- {{{{ business_name }}}}
- {{{{ city }}}}
- {{{{ phone }}}}

These section IDs MUST remain:
- id="hero"
- id="services"
- id="contact"

WORKING CONTACT FORM - IF THE TEMPLATE HAS A CONTACT FORM:
If the template includes a contact form, it MUST work. Follow these steps exactly:

1. Read the file "../../_shared/contact-form-handler.js" (relative to this directory)
2. Copy the ENTIRE JavaScript code and paste it inside a <script> tag before </body> - do NOT use <script src="...">, the code must be INLINE in index.html
3. If the template already has form JavaScript, REPLACE it entirely with the code from that file.

REQUIRED FORM STRUCTURE:
The form element MUST have these attributes:
- id="contactForm" (required - the JS looks for this ID)
- data-api-url="https://magnum-email-api.joaquinkeonimenendez.workers.dev" (required - the email API endpoint)
- data-business-name="{{{{ business_name }}}}" (optional - defaults to page title)

REQUIRED FORM FIELDS (use these exact name attributes):
- name="name" (customer's name) - REQUIRED
- name="email" (customer's email) - REQUIRED
- name="message" (customer's message) - REQUIRED
- name="phone" (customer's phone) - optional
- name="service" (service type dropdown/select) - optional

FORM STATUS ELEMENT:
Add an element with id="formStatus" near the form for success/error messages:
<div id="formStatus" class="form-status"></div>

Add CSS for the status element:
.form-status {{ display: none; padding: 1rem; border-radius: 8px; margin-top: 1rem; }}
.form-status.success {{ display: block; background: #d4edda; color: #155724; border: 1px solid #c3e6cb; }}
.form-status.error {{ display: block; background: #f8d7da; color: #721c24; border: 1px solid #f5c6cb; }}

OPTIONAL JINJA2 VARIABLES YOU MAY USE:
These are available if you want to add sections or enhance existing ones:
- {{{{ phone_formatted }}}} - Phone for tel: links (digits only)
- {{{{ address }}}} - Street address
- {{{{ rating }}}} - Star rating (1-5)
- {{{{ review_count }}}} - Number of reviews
- {{{{ google_maps_url }}}} - Link to Google Maps
- {{{{ website }}}} - Business website URL
- {{{{ description }}}} - Business description
- {{{{ categories }}}} - List of business categories
- {{{{ hours }}}} - Business hours dict (e.g., {{"Monday": "8AM-5PM"}})
- {{{{ is_24_7 }}}} - Boolean, true if business operates 24/7 (based on scraped hours)
- {{{{ photos }}}} - List of up to 6 photo objects, each with 'local_path' attribute (photos that relate to the business - we don't know exactly what they show, so keep text in the section about them general)
- {{{{ has_photos }}}} - Boolean, true if photos available
- {{{{ reviews }}}} - List of 3 real customer review objects from Google Maps, each with:
  - 'name' - Reviewer's name (string)
  - 'rating' - Star rating (integer 1-5)
  - 'text' - Review text (string)

IMPORTANT - 24/7 REFERENCES:
If the template has ANY reference to "24/7", "24 hours", "around the clock", or similar 24-hour availability messaging, it MUST be wrapped in a conditional:
{{% if is_24_7 %}}24/7 Emergency Service{{% endif %}}
NOT all businesses are open 24/7, so hardcoding this would be inaccurate. Check the existing template for hardcoded 24/7 text and wrap it in conditionals.

Use Jinja2 conditionals for optional variables:
{{% if rating %}}{{{{ rating }}}}{{% endif %}}
{{% if has_photos %}}{{% for photo in photos %}}<img src="{{{{ photo.local_path }}}}">{{% endfor %}}{{% endif %}}

REAL CUSTOMER REVIEWS SECTION (HIGHLY RECOMMENDED):
If the template has a testimonials/reviews section (or you want to add one), it MUST use real customer reviews.
This is optional but highly recommended - real reviews build trust with social proof.
If you include a reviews section, you MUST use this exact Jinja2 pattern:

{{% if reviews and reviews|length > 0 %}}
{{{{# Real reviews from Google Maps #}}}}
{{% for review in reviews %}}
<div class="testimonial-card">
    <div class="testimonial-stars">
        {{% for i in range(review.rating|int) %}}<span>★</span>{{% endfor %}}{{% for i in range(5 - review.rating|int) %}}<span style="opacity: 0.3;">★</span>{{% endfor %}}
    </div>
    <p class="testimonial-text">{{{{ review.text }}}}</p>
    <div class="testimonial-author">
        <div class="testimonial-avatar">{{{{ review.name[:2]|upper }}}}</div>
        <div class="testimonial-name">{{{{ review.name }}}}</div>
    </div>
</div>
{{% endfor %}}
{{% else %}}
{{{{# Fallback placeholder reviews when no real reviews available #}}}}
<!-- Add 3 placeholder testimonial cards here with generic positive reviews -->
{{% endif %}}

The star rating loop dynamically shows filled stars (★) for the rating and faded stars for the remainder.
Always include a fallback with 3 placeholder reviews in case real reviews aren't available.

⚠️ JINJA2 SYNTAX - CRITICAL (WILL FAIL VALIDATION IF WRONG) ⚠️
This template uses JINJA2, NOT Django. Using Django syntax will cause the variant to FAIL.

WRONG (Django - will FAIL validation):
- {{{{ value|default:fallback }}}}
- {{{{ items|slice:":6" }}}}
- Any colon after a pipe character (|filter:value) is WRONG

CORRECT (Jinja2):
- {{{{ value|default(fallback) }}}}
- {{{{ items[:6] }}}}
- Filters use parentheses, slicing uses Python syntax

- Example: {{{{ phone_formatted|default(phone) }}}} is CORRECT
- Example: {{{{ phone_formatted|default:phone }}}} is WRONG and will cause errors
- Example: {{% for photo in photos[:6] %}} is CORRECT
- Example: {{% for photo in photos|slice:":6" %}} is WRONG and will cause errors
- Do NOT invent new Jinja2 variables. Only use the ones listed above.

Double-check ALL filter usage before finishing!

BEFORE FINISHING - SELF CHECK:
1. HERO IMAGE: Does it CLEARLY show {display_name} work/tools/services? Would someone know this is a {display_name} site from ONLY the image?
2. DESIGN VIBE: Does this look like a {display_name} website? Does it match what real {display_name} websites look like?

If NO to either, fix it before continuing.

WHEN FINISHED:
Create a file called completed.txt with a brief description of the style changes you made.

WARNING: You MUST actually edit index.html BEFORE creating completed.txt.
We will verify the file has changed. If you create completed.txt without making real changes to index.html, the variant will be rejected and you will have wasted everyone's time.
Do NOT just describe changes you "would make" - actually make them.
"""

    # Run Claude headlessly - use cwd parameter instead of os.chdir() for thread safety
    result = run_claude_with_tracking(
        cmd='claude --dangerously-skip-permissions --print --model claude-opus-4-20250514 -p -',
        cwd=str(variant_dir),
        timeout=2100,  # 35 minutes
        input_text=prompt,
        context=f"{business_type}/{variant_name}",
    )

    if result.returncode == 0:
        # Check for completion signal file
        completed_file = variant_dir / "completed.txt"
        if not completed_file.exists():
            logger.warning(f"Variant {variant_name} missing completed.txt - agent did not finish")
            return False, variant_dir, "Agent did not create completed.txt - modifications incomplete"

        # Validate the variant
        is_valid, errors = validate_template(variant_dir)
        if is_valid:
            # Create guidance files for future editing (AGENTS.md for Codex, CLAUDE.md for Claude)
            guidance_content = get_agents_md_content(business_type)
            (variant_dir / "AGENTS.md").write_text(guidance_content, encoding='utf-8')
            (variant_dir / "CLAUDE.md").write_text(guidance_content, encoding='utf-8')

            # Create owner.txt for contact form email routing
            (variant_dir / "owner.txt").write_text('joshfromkeonidesign@gmail.com', encoding='utf-8')

            logger.info(f"Variant {variant_name} generated successfully")
            return True, variant_dir, "Variant generated and validated"
        else:
            logger.warning(f"Variant validation failed: {errors}")
            return False, variant_dir, f"Validation failed: {', '.join(errors)}"
    else:
        error_detail = result.stderr or result.stdout or f"(no output, exit code {result.returncode})"
        logger.error(f"Variant generation failed for {variant_name}: returncode={result.returncode}, stderr={result.stderr!r}, stdout_len={len(result.stdout) if result.stdout else 0}")
        return False, variant_dir, f"Generation failed: {error_detail}"
