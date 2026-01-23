"""Cloudflare Pages deployment for WebsiteSeller."""

import subprocess
import logging
import shutil
import os
from pathlib import Path
from typing import Tuple, Optional
from dataclasses import dataclass

logger = logging.getLogger(__name__)


def get_wrangler_cmd() -> str:
    """Get the correct wrangler command for the current OS."""
    if os.name == 'nt':  # Windows
        return 'wrangler.cmd'
    return 'wrangler'


@dataclass
class DeployResult:
    """Result of a deployment operation."""
    success: bool
    url: Optional[str] = None
    message: str = ""


class CloudflareDeployer:
    """Handles deployment to Cloudflare Pages via Wrangler CLI."""

    def __init__(self, project_name: str, output_dir: Path):
        """
        Initialize Cloudflare deployer.

        Args:
            project_name: Cloudflare Pages project name
            output_dir: Local directory to deploy (the output folder)
        """
        self.project_name = project_name
        self.output_dir = output_dir

    @staticmethod
    def check_wrangler_installed() -> Tuple[bool, str]:
        """Check if Wrangler CLI is installed."""
        try:
            result = subprocess.run(
                [get_wrangler_cmd(), "--version"],
                capture_output=True,
                timeout=10,
                encoding='utf-8',
                errors='replace'
            )
            if result.returncode == 0:
                version = result.stdout.strip() if result.stdout else "installed"
                return True, version
            return False, "Wrangler not found"
        except FileNotFoundError:
            return False, "Wrangler not installed. Run: npm install -g wrangler"
        except subprocess.TimeoutExpired:
            return False, "Wrangler check timed out"
        except Exception as e:
            return False, f"Error checking wrangler: {e}"

    @staticmethod
    def check_logged_in() -> Tuple[bool, str]:
        """Check if user is logged into Cloudflare."""
        try:
            result = subprocess.run(
                [get_wrangler_cmd(), "whoami"],
                capture_output=True,
                timeout=15,
                encoding='utf-8',
                errors='replace'
            )
            if result.returncode == 0 and result.stdout and "You are logged in" in result.stdout:
                return True, result.stdout.strip()
            # returncode 0 usually means logged in even if output parsing fails
            if result.returncode == 0:
                return True, "Logged in"
            return False, "Not logged in. Run: wrangler login"
        except FileNotFoundError:
            return False, "Wrangler not installed"
        except subprocess.TimeoutExpired:
            return False, "Login check timed out"
        except Exception as e:
            return False, f"Error checking login: {e}"

    def _ensure_project_exists(self, env: dict) -> None:
        """Create the project if it doesn't exist."""
        try:
            # Check if project exists
            result = subprocess.run(
                [get_wrangler_cmd(), "pages", "project", "list"],
                capture_output=True,
                timeout=30,
                encoding='utf-8',
                errors='replace',
                env=env
            )

            if result.returncode == 0 and self.project_name in (result.stdout or ''):
                logger.debug(f"Project {self.project_name} already exists")
                return

            # Project doesn't exist, create it
            logger.info(f"Creating Cloudflare Pages project: {self.project_name}")
            create_result = subprocess.run(
                [
                    get_wrangler_cmd(), "pages", "project", "create",
                    self.project_name,
                    "--production-branch", "main"
                ],
                capture_output=True,
                timeout=30,
                encoding='utf-8',
                errors='replace',
                env=env
            )

            if create_result.returncode == 0:
                logger.info(f"Created project: {self.project_name}")
            else:
                # Project might already exist (race condition) or other issue
                logger.warning(f"Project creation returned: {create_result.stderr or create_result.stdout}")

        except Exception as e:
            logger.warning(f"Could not ensure project exists: {e}")

    def deploy(self) -> DeployResult:
        """
        Deploy the output directory to Cloudflare Pages.

        Returns:
            DeployResult with success status, URL, and message
        """
        # Verify output directory exists
        if not self.output_dir.exists():
            return DeployResult(
                success=False,
                message=f"Output directory not found: {self.output_dir}"
            )

        # Check wrangler is installed
        installed, msg = self.check_wrangler_installed()
        if not installed:
            return DeployResult(success=False, message=msg)

        # Check logged in
        logged_in, msg = self.check_logged_in()
        if not logged_in:
            return DeployResult(success=False, message=msg)

        try:
            logger.info(f"Deploying {self.output_dir} to Cloudflare Pages project: {self.project_name}")

            # Set up environment for non-interactive mode
            env = os.environ.copy()
            env['CI'] = 'true'
            env['WRANGLER_SEND_METRICS'] = 'false'

            # First, ensure project exists (create if needed)
            self._ensure_project_exists(env)

            result = subprocess.run(
                [
                    get_wrangler_cmd(), "pages", "deploy",
                    str(self.output_dir),
                    "--project-name", self.project_name,
                    "--branch", "main",
                    "--commit-dirty=true"
                ],
                capture_output=True,
                timeout=300,  # 5 minute timeout
                encoding='utf-8',
                errors='replace',
                env=env
            )

            if result.returncode == 0:
                # Try to extract URL from output
                url = None
                for line in result.stdout.split('\n'):
                    if '.pages.dev' in line or 'https://' in line:
                        # Extract URL
                        import re
                        urls = re.findall(r'https://[^\s]+', line)
                        if urls:
                            url = urls[0].rstrip(')')
                            break

                if not url:
                    url = f"https://{self.project_name}.pages.dev"

                logger.info(f"Deploy successful: {url}")
                return DeployResult(
                    success=True,
                    url=url,
                    message="Deployment successful!"
                )
            else:
                error = result.stderr or result.stdout or "Unknown error"
                logger.error(f"Deploy failed: {error}")
                return DeployResult(
                    success=False,
                    message=f"Deployment failed: {error}"
                )

        except subprocess.TimeoutExpired:
            return DeployResult(
                success=False,
                message="Deployment timed out after 5 minutes"
            )
        except Exception as e:
            logger.exception(f"Deployment error: {e}")
            return DeployResult(
                success=False,
                message=f"Deployment error: {e}"
            )

    @staticmethod
    def create_project(project_name: str) -> Tuple[bool, str]:
        """
        Create a new Cloudflare Pages project.

        Note: Projects are auto-created on first deploy with direct upload,
        so this is mainly for verification.
        """
        try:
            result = subprocess.run(
                [get_wrangler_cmd(), "pages", "project", "list"],
                capture_output=True,
                timeout=30,
                encoding='utf-8',
                errors='replace'
            )

            if result.returncode == 0:
                if project_name in result.stdout:
                    return True, f"Project '{project_name}' already exists"
                return True, f"Project '{project_name}' will be created on first deploy"

            return False, f"Could not list projects: {result.stderr}"

        except Exception as e:
            return False, f"Error: {e}"

    def reset_project(self) -> DeployResult:
        """
        Reset the Cloudflare Pages project by deleting and recreating it.

        This is necessary because Cloudflare Pages direct uploads are additive -
        deleted local files are not removed from the deployment. The only way
        to fully clean up is to delete the project and recreate it.

        Returns:
            DeployResult with success status and message
        """
        # Check wrangler is installed
        installed, msg = self.check_wrangler_installed()
        if not installed:
            return DeployResult(success=False, message=msg)

        # Check logged in
        logged_in, msg = self.check_logged_in()
        if not logged_in:
            return DeployResult(success=False, message=msg)

        env = os.environ.copy()
        env['CI'] = 'true'
        env['WRANGLER_SEND_METRICS'] = 'false'

        try:
            # Step 1: Delete the project
            logger.info(f"Deleting Cloudflare Pages project: {self.project_name}")
            delete_result = subprocess.run(
                [get_wrangler_cmd(), "pages", "project", "delete", self.project_name, "--yes"],
                capture_output=True,
                timeout=60,
                encoding='utf-8',
                errors='replace',
                env=env,
                input="y\n"  # Confirm deletion
            )

            if delete_result.returncode != 0:
                # Project might not exist, which is fine
                if "not found" not in (delete_result.stderr or '').lower():
                    logger.warning(f"Delete returned: {delete_result.stderr or delete_result.stdout}")

            # Step 2: Recreate the project
            logger.info(f"Recreating Cloudflare Pages project: {self.project_name}")
            create_result = subprocess.run(
                [
                    get_wrangler_cmd(), "pages", "project", "create",
                    self.project_name,
                    "--production-branch", "main"
                ],
                capture_output=True,
                timeout=30,
                encoding='utf-8',
                errors='replace',
                env=env
            )

            if create_result.returncode == 0:
                logger.info(f"Project reset successful: {self.project_name}")
                return DeployResult(
                    success=True,
                    url=f"https://{self.project_name}.pages.dev",
                    message="Project reset successfully. Deploy to add new content."
                )
            else:
                error = create_result.stderr or create_result.stdout or "Unknown error"
                return DeployResult(
                    success=False,
                    message=f"Failed to recreate project: {error}"
                )

        except subprocess.TimeoutExpired:
            return DeployResult(
                success=False,
                message="Project reset timed out"
            )
        except Exception as e:
            logger.exception(f"Project reset error: {e}")
            return DeployResult(
                success=False,
                message=f"Project reset error: {e}"
            )
