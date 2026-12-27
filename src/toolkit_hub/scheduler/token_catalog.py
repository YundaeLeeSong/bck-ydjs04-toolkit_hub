from __future__ import annotations

# Declarative metadata catalog for Zoom OAuth and Gmail SMTP SQLite configuration.
# Contains zero hardcoded personal credentials, emails, names, phone numbers, or real IDs.
TOKEN_METADATA_CATALOG: dict[str, dict] = {
    "ZOOM_ACCOUNT_ID": {
        "service_name": "zoom",
        "label": "Zoom Account ID",
        "category": "required_credential",
        "is_required": True,
        "is_secret": False,
        "default_value": "",
        "input_type": "text",
        "placeholder": "e.g. <22-char Zoom Account ID>",
        "help_text": (
            "1. Sign in to marketplace.zoom.us -> Develop -> Build App -> Server-to-Server OAuth. "
            "2. Open App Credentials and copy the Account ID."
        ),
    },
    "ZOOM_CLIENT_ID": {
        "service_name": "zoom",
        "label": "Zoom OAuth Client ID",
        "category": "required_credential",
        "is_required": True,
        "is_secret": False,
        "default_value": "",
        "input_type": "text",
        "placeholder": "e.g. <22-char Zoom Client ID>",
        "help_text": (
            "From your Zoom Server-to-Server OAuth app -> App Credentials -> copy the Client ID."
        ),
    },
    "ZOOM_CLIENT_SECRET": {
        "service_name": "zoom",
        "label": "Zoom OAuth Client Secret",
        "category": "required_credential",
        "is_required": True,
        "is_secret": True,
        "default_value": "",
        "input_type": "password",
        "placeholder": "32-character Zoom Client Secret",
        "help_text": (
            "From App Credentials -> copy Client Secret. Ensure scope meeting:write:admin "
            "(or meeting:write:meeting) is enabled under Scopes and the app is Activated."
        ),
    },
    "ZOOM_SECRET_TOKEN": {
        "service_name": "zoom",
        "label": "Zoom Webhook Secret Token (Optional)",
        "category": "optional_setting",
        "is_required": False,
        "is_secret": True,
        "default_value": "",
        "input_type": "password",
        "placeholder": "Optional webhook secret token",
        "help_text": (
            "Optional token from Zoom Marketplace -> Feature -> Access -> Secret Token "
            "(only needed if verifying inbound Zoom webhooks)."
        ),
    },
    "ZOOM_VERIFICATION_TOKEN": {
        "service_name": "zoom",
        "label": "Zoom Verification Token (Optional)",
        "category": "optional_setting",
        "is_required": False,
        "is_secret": True,
        "default_value": "",
        "input_type": "password",
        "placeholder": "Optional legacy verification token",
        "help_text": "Optional legacy verification token from Zoom Marketplace Feature page.",
    },
    "ZOOM_ACCESS_TOKEN": {
        "service_name": "zoom",
        "label": "Cached Zoom OAuth Bearer Token (Auto-Managed)",
        "category": "auto_cached_token",
        "is_required": False,
        "is_secret": True,
        "default_value": "",
        "input_type": "readonly",
        "placeholder": "Auto-negotiated and cached in SQLite on first Zoom sync",
        "help_text": (
            "Automatically requested via OAuth account_credentials grant and persisted in SQLite "
            "with its UTC expiration timestamp (expires_at)."
        ),
    },
    "SMTP_USERNAME": {
        "service_name": "smtp",
        "label": "Gmail / SMTP Account Username",
        "category": "required_credential",
        "is_required": True,
        "is_secret": False,
        "default_value": "",
        "input_type": "text",
        "placeholder": "your.email@gmail.com",
        "help_text": "Full Gmail address used to authenticate with the SMTP server.",
    },
    "SMTP_PASSWORD": {
        "service_name": "smtp",
        "label": "Gmail 16-Character App Password",
        "category": "required_credential",
        "is_required": True,
        "is_secret": True,
        "default_value": "",
        "input_type": "password",
        "placeholder": "xxxx xxxx xxxx xxxx (16-char Google App Password)",
        "help_text": (
            "1. Open Google Account -> Security -> enable 2-Step Verification. "
            "2. Search 'App passwords' -> create an App Password and paste the 16-character code."
        ),
    },
    "SMTP_HOST": {
        "service_name": "smtp",
        "label": "SMTP Server Host",
        "category": "trivial_default",
        "is_required": False,
        "is_secret": False,
        "default_value": "smtp.gmail.com",
        "input_type": "text",
        "placeholder": "smtp.gmail.com",
        "help_text": "Defaulted to smtp.gmail.com for Google mail delivery.",
    },
    "SMTP_PORT": {
        "service_name": "smtp",
        "label": "SMTP Port",
        "category": "trivial_default",
        "is_required": False,
        "is_secret": False,
        "default_value": "465",
        "input_type": "number",
        "placeholder": "465",
        "help_text": "Defaulted to 465 (implicit SSL). Use 587 if SMTP_SECURITY is STARTTLS.",
    },
    "SMTP_SECURITY": {
        "service_name": "smtp",
        "label": "SMTP Transport Security",
        "category": "trivial_default",
        "is_required": False,
        "is_secret": False,
        "default_value": "SSL",
        "input_type": "select",
        "options": ["SSL", "STARTTLS"],
        "placeholder": "SSL",
        "help_text": "Defaulted to SSL (port 465). Select STARTTLS for port 587.",
    },
    "EMAIL_TIMEOUT": {
        "service_name": "smtp",
        "label": "SMTP Connection Timeout (sec)",
        "category": "trivial_default",
        "is_required": False,
        "is_secret": False,
        "default_value": "10",
        "input_type": "number",
        "placeholder": "10",
        "help_text": "Defaulted to 10 seconds before timing out an SMTP connection attempt.",
    },
    "EMAIL_NONINTERACTIVE": {
        "service_name": "smtp",
        "label": "Non-Interactive Send Mode",
        "category": "trivial_default",
        "is_required": False,
        "is_secret": False,
        "default_value": "0",
        "input_type": "select",
        "options": ["0", "1"],
        "placeholder": "0",
        "help_text": "Defaulted to 0 (confirm recipient list before sending). Set to 1 to send immediately.",
    },
    "REPORT_DEFAULT_COMMENT": {
        "service_name": "smtp",
        "label": "Default Report Comment / Message",
        "category": "trivial_default",
        "is_required": False,
        "is_secret": False,
        "default_value": "Scribes are attached...",
        "input_type": "text",
        "placeholder": "Scribes are attached...",
        "help_text": (
            "Default message pre-filled when opening a student report. One-off edits in the report "
            "composer are transient and not persisted unless saved as the new default message."
        ),
    },
    "SMTP_SENDER": {
        "service_name": "smtp",
        "label": "Sender From Address (Auto-Fallback)",
        "category": "optional_setting",
        "is_required": False,
        "is_secret": False,
        "default_value": "",
        "input_type": "text",
        "placeholder": "Defaults to SMTP_USERNAME when left blank",
        "help_text": "Optional custom From address. Automatically falls back to SMTP_USERNAME if blank.",
    },
    "REPORT_SENDER_NAME": {
        "service_name": "smtp",
        "label": "Report Signature Tutor Name",
        "category": "optional_setting",
        "is_required": False,
        "is_secret": False,
        "default_value": "",
        "input_type": "text",
        "placeholder": "Defaults to OS system username when left blank",
        "help_text": (
            "Display name rendered in the HTML email report signature block. "
            "Automatically falls back to the current OS system username if left blank."
        ),
    },
    "REPORT_SENDER_PHONE": {
        "service_name": "smtp",
        "label": "Report Signature Phone (Optional)",
        "category": "optional_setting",
        "is_required": False,
        "is_secret": False,
        "default_value": "",
        "input_type": "text",
        "placeholder": "Optional contact phone (omitted when blank)",
        "help_text": (
            "Optional contact phone number rendered in the HTML email report signature block. "
            "Omitted from the signature when left blank."
        ),
    },
}
