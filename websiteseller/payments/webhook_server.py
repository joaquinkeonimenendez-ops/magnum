"""Flask webhook server for Stripe payment events."""

from flask import Flask, request, jsonify
import threading
import logging
from typing import Callable, Optional
from .webhook_handler import StripeWebhookHandler

logger = logging.getLogger(__name__)


class StripeWebhookServer:
    """Flask server to receive Stripe webhooks."""

    def __init__(
        self,
        webhook_secret: str,
        port: int = 5050,
        on_webhook_event: Optional[Callable] = None
    ):
        """
        Initialize webhook server.

        Args:
            webhook_secret: Stripe webhook signing secret
            port: Port to run the server on
            on_webhook_event: Callback function that receives processed webhook data
        """
        self.port = port
        self.webhook_handler = StripeWebhookHandler(webhook_secret)
        self.on_webhook_event = on_webhook_event
        self.app = Flask(__name__)
        self.server_thread = None
        self._setup_routes()

        # Disable Flask's default logging
        log = logging.getLogger('werkzeug')
        log.setLevel(logging.ERROR)

    def _setup_routes(self):
        """Setup Flask routes."""

        @self.app.route('/webhook', methods=['POST'])
        def webhook():
            """Stripe webhook endpoint."""
            payload = request.data
            sig_header = request.headers.get('Stripe-Signature')

            if not sig_header:
                logger.error("Missing Stripe-Signature header")
                return jsonify({"error": "Missing signature"}), 400

            # Verify signature and construct event
            event = self.webhook_handler.verify_signature(payload, sig_header)
            if not event:
                return jsonify({"error": "Invalid signature"}), 400

            # Handle the event
            try:
                result = self.webhook_handler.handle_event(event)

                # Call the callback with the result
                if self.on_webhook_event:
                    try:
                        self.on_webhook_event(result)
                    except Exception as e:
                        logger.error(f"Error in webhook callback: {e}")

                return jsonify({"status": "success", "result": result}), 200

            except Exception as e:
                logger.error(f"Error processing webhook: {e}")
                return jsonify({"error": str(e)}), 500

        @self.app.route('/health', methods=['GET'])
        def health():
            """Health check endpoint."""
            return jsonify({"status": "healthy"}), 200

    def start(self):
        """Start the webhook server in a background thread."""
        if self.server_thread and self.server_thread.is_alive():
            logger.warning("Webhook server is already running")
            return

        def run_server():
            logger.info(f"Starting Stripe webhook server on port {self.port}")
            self.app.run(host='0.0.0.0', port=self.port, debug=False, use_reloader=False)

        self.server_thread = threading.Thread(target=run_server, daemon=True)
        self.server_thread.start()
        logger.info(f"Webhook server started on http://0.0.0.0:{self.port}")

    def stop(self):
        """Stop the webhook server."""
        # Flask doesn't have a clean shutdown method when running in a thread
        # The daemon thread will automatically stop when the main program exits
        logger.info("Webhook server will stop when application exits")
