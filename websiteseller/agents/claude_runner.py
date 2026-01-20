"""Claude Code agent runner for generating templates and variants."""

import subprocess
import logging
import re
from pathlib import Path
from typing import Optional, List, Tuple
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass
class VariantStyle:
    """Defines a visual style for template variants."""
    name: str
    description: str
    primary_color: str
    secondary_color: str
    accent_color: str
    style_keywords: List[str]


# 10 predefined style variations
VARIANT_STYLES: List[VariantStyle] = [
    VariantStyle(
        name="modern_blue",
        description="Clean modern design with professional blue tones",
        primary_color="#1e40af",
        secondary_color="#3b82f6",
        accent_color="#60a5fa",
        style_keywords=["modern", "clean", "professional", "minimalist"],
    ),
    VariantStyle(
        name="warm_earth",
        description="Warm earthy tones with rustic appeal",
        primary_color="#92400e",
        secondary_color="#d97706",
        accent_color="#fbbf24",
        style_keywords=["warm", "earthy", "rustic", "traditional"],
    ),
    VariantStyle(
        name="fresh_green",
        description="Fresh green color scheme suggesting growth and trust",
        primary_color="#166534",
        secondary_color="#22c55e",
        accent_color="#86efac",
        style_keywords=["fresh", "natural", "trustworthy", "eco-friendly"],
    ),
    VariantStyle(
        name="bold_red",
        description="Bold red design conveying energy and urgency",
        primary_color="#991b1b",
        secondary_color="#dc2626",
        accent_color="#f87171",
        style_keywords=["bold", "energetic", "urgent", "powerful"],
    ),
    VariantStyle(
        name="elegant_purple",
        description="Elegant purple tones suggesting quality and expertise",
        primary_color="#581c87",
        secondary_color="#9333ea",
        accent_color="#c084fc",
        style_keywords=["elegant", "premium", "expert", "sophisticated"],
    ),
    VariantStyle(
        name="industrial_gray",
        description="Industrial gray scheme for a solid, reliable feel",
        primary_color="#374151",
        secondary_color="#6b7280",
        accent_color="#9ca3af",
        style_keywords=["industrial", "solid", "reliable", "professional"],
    ),
    VariantStyle(
        name="ocean_teal",
        description="Calming ocean teal colors for a refreshing look",
        primary_color="#0d9488",
        secondary_color="#14b8a6",
        accent_color="#5eead4",
        style_keywords=["calming", "refreshing", "modern", "tech"],
    ),
    VariantStyle(
        name="sunset_orange",
        description="Vibrant sunset orange for an energetic presence",
        primary_color="#c2410c",
        secondary_color="#ea580c",
        accent_color="#fb923c",
        style_keywords=["vibrant", "energetic", "warm", "inviting"],
    ),
    VariantStyle(
        name="midnight_dark",
        description="Dark mode design with deep blues and contrast",
        primary_color="#1e293b",
        secondary_color="#334155",
        accent_color="#64748b",
        style_keywords=["dark", "modern", "sleek", "contrast"],
    ),
    VariantStyle(
        name="classic_navy",
        description="Classic navy blue for timeless professionalism",
        primary_color="#1e3a5f",
        secondary_color="#2563eb",
        accent_color="#93c5fd",
        style_keywords=["classic", "timeless", "professional", "trusted"],
    ),
]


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


def run_claude_agent(
    prompt: str,
    working_dir: Path,
    timeout: int = 300,
) -> Tuple[bool, str]:
    """
    Run Claude Code agent with the given prompt.

    Args:
        prompt: The prompt to send to Claude
        working_dir: Directory to run the command in
        timeout: Maximum time in seconds (default 5 minutes)

    Returns:
        Tuple of (success: bool, output: str)
    """
    import os
    import shutil

    try:
        # Ensure working directory exists
        working_dir.mkdir(parents=True, exist_ok=True)

        # Find claude executable - on Windows need to use shell=True or find full path
        claude_cmd = shutil.which("claude")
        if not claude_cmd:
            # Try Windows-specific locations
            npm_path = Path(os.environ.get("APPDATA", "")) / "npm" / "claude.cmd"
            if npm_path.exists():
                claude_cmd = str(npm_path)
            else:
                logger.error("Claude CLI not found. Ensure 'claude' is in PATH")
                return False, "Claude CLI not found. Please install Claude Code."

        # Run Claude in a visible terminal window so user can watch
        # --dangerously-skip-permissions: skip all permission prompts
        # -p: the prompt
        logger.info(f"Running Claude in {working_dir}")

        # Run Claude headless with --print flag
        result = subprocess.run(
            [claude_cmd, "--print", "--dangerously-skip-permissions", "-p", prompt],
            cwd=str(working_dir),
            capture_output=True,
            text=True,
            timeout=timeout,
        )

        if result.returncode == 0:
            # Check if index.html was created
            index_html = working_dir / "index.html"
            if index_html.exists():
                return True, "Success"
            else:
                return False, "No index.html created"
        else:
            return False, result.stderr or f"Exit code {result.returncode}"

    except subprocess.TimeoutExpired:
        logger.error(f"Claude agent timed out after {timeout}s")
        return False, f"Timeout after {timeout} seconds"
    except FileNotFoundError:
        logger.error("Claude CLI not found. Ensure 'claude' is in PATH")
        return False, "Claude CLI not found. Please install Claude Code."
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
    errors = []

    # Find HTML files
    html_files = list(folder_path.glob("*.html")) + list(folder_path.glob("**/*.html"))
    if not html_files:
        errors.append("No HTML files found in template")
        return False, errors

    # Check index.html specifically
    index_html = folder_path / "index.html"
    if not index_html.exists():
        errors.append("index.html not found")
        return False, errors

    try:
        content = index_html.read_text(encoding='utf-8')
    except Exception as e:
        errors.append(f"Cannot read index.html: {e}")
        return False, errors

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

RESEARCH FIRST - THIS IS CRITICAL:

Step 1 (PRIMARY): Search for "{display_name} website design best practices" or "best {display_name} website examples" to find articles about what makes a great {display_name} website.

Step 2 (SECONDARY): Search "{display_name}s near me" or "{display_name} in Los Angeles" and VISIT 2-3 actual business websites (like "Mike's {display_name} Service" or "ABC {display_name}") to see real-world examples of layouts, sections, and features.

IMPORTANT: If you cannot find good design practice articles in Step 1, then Step 2 becomes your PRIMARY research - visit more real business websites instead.

Always do BOTH steps if possible. Use insights from design articles AND real business websites to inform your template.

VISUAL DESIGN PRIORITY:
- Make this template VISUALLY APPEALING - it needs to impress business owners at first glance
- Use a LARGE hero image or background that fills the viewport (use placeholder from unsplash or picsum)
- Include high-quality placeholder images throughout (services, about section, gallery)
- Modern, clean aesthetic with plenty of whitespace
- Eye-catching call-to-action buttons
- Professional color scheme that conveys trust and expertise

REQUIRED SECTIONS (use these exact IDs):
- id="hero" - FULL-WIDTH hero section with large background image, business name, tagline, and prominent call-to-action
- id="services" - Services section with icons or images for each service
- id="about" - About section, ideally with an image
- id="contact" - Contact information section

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
- {{{{ photos }}}} - List of up to 6 photo objects, each with 'local_path' attribute (real business photos from Google Maps)
- {{{{ has_photos }}}} - Boolean, true if photos are available

Use Jinja2 conditionals for optional fields, e.g.:
{{% if description %}}{{{{ description }}}}{{% endif %}}
{{% if has_photos %}}{{% for photo in photos %}}<img src="{{{{ photo.local_path }}}}">{{% endfor %}}{{% endif %}}

REQUIRED CSS (inline in <style> tag):
- Use CSS variables: --primary-color, --secondary-color, --accent-color
- Mobile-responsive using flexbox/grid
- Sticky header with navigation
- Professional footer with contact info
- Smooth hover effects and transitions
- Modern typography (use Google Fonts)

ADDITIONAL FEATURES:
Based on your research of real {display_name} websites, add sections that would be valuable:
- Testimonials/reviews section
- Service area coverage
- Emergency services callout
- Photo gallery showcasing work
- Trust badges and certifications
- FAQ section

Create index.html with a complete, visually impressive template that would make a local {display_name} business owner say "I want that website!"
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
- `{{{{ photos }}}}` - List of up to 6 photo objects with `local_path` attribute
- `{{{{ has_photos }}}}` - Boolean, true if photos available

### Using Conditionals
Wrap optional variables in conditionals:
```jinja2
{{% if description %}}
  <p>{{{{ description }}}}</p>
{{% endif %}}

{{% if has_photos %}}
  {{% for photo in photos %}}
    <img src="{{{{ photo.local_path }}}}" alt="Work photo">
  {{% endfor %}}
{{% endif %}}

{{% if hours %}}
  {{% for day, time in hours.items() %}}
    <p>{{{{ day }}}}: {{{{ time }}}}</p>
  {{% endfor %}}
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

    # Create AGENTS.md for Codex editor guidance
    agents_md_path = master_dir / "AGENTS.md"
    agents_md_content = get_agents_md_content(business_type)
    agents_md_path.write_text(agents_md_content, encoding='utf-8')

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
    style: VariantStyle,
) -> Tuple[bool, Path, str]:
    """
    Generate a style variant from a master template.

    Args:
        business_type: The type of business
        master_dir: Path to the master template directory
        output_dir: Base directory for variants
        variant_name: Name for this variant (e.g., "modern_blue")
        style: VariantStyle with colors and description

    Returns:
        Tuple of (success: bool, variant_path: Path, message: str)
    """
    variant_dir = output_dir / business_type / variant_name
    variant_dir.mkdir(parents=True, exist_ok=True)

    # Copy master template to variant dir first
    master_index = master_dir / "index.html"
    if not master_index.exists():
        return False, variant_dir, "Master template index.html not found"

    # Read master content
    try:
        master_content = master_index.read_text(encoding='utf-8')
    except Exception as e:
        return False, variant_dir, f"Cannot read master template: {e}"

    prompt = f"""Modify this HTML template to use a new color scheme and visual style.

CURRENT TEMPLATE:
{master_content[:5000]}... (truncated)

NEW STYLE: {style.description}

COLOR SCHEME:
- Primary: {style.primary_color}
- Secondary: {style.secondary_color}
- Accent: {style.accent_color}

STYLE KEYWORDS: {', '.join(style.style_keywords)}

REQUIREMENTS:
1. Update the CSS color variables to use the new colors
2. Adjust the visual styling to match the style keywords
3. Keep ALL Jinja2 template variables exactly as they are:
   - {{{{ business_name }}}}
   - {{{{ city }}}}
   - {{{{ phone }}}}
   - {{{{ address }}}}
   - {{{{ rating }}}}
   - {{{{ review_count }}}}
4. Keep ALL section IDs exactly as they are (hero, services, about, contact)
5. Maintain the same HTML structure and functionality
6. You may adjust fonts, spacing, shadows, borders to match the style

Create the modified index.html file with the new styling.
"""

    logger.info(f"Generating variant {variant_name} for {business_type}")

    success, output = run_claude_agent(prompt, variant_dir, timeout=180)

    if success:
        # Validate the variant
        is_valid, errors = validate_template(variant_dir)
        if is_valid:
            logger.info(f"Variant {variant_name} generated successfully")
            return True, variant_dir, "Variant generated and validated"
        else:
            logger.warning(f"Variant validation failed: {errors}")
            return False, variant_dir, f"Validation failed: {', '.join(errors)}"
    else:
        return False, variant_dir, f"Generation failed: {output}"


def get_style_for_index(index: int) -> VariantStyle:
    """Get a style by index, cycling through available styles."""
    return VARIANT_STYLES[index % len(VARIANT_STYLES)]
