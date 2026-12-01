import subprocess
import os
import shutil
import webbrowser
import re
from urllib.parse import quote, urlsplit


WEBSITE_ALIASES = {
    "google": "https://www.google.com",
    "youtube": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "chatgpt": "https://chatgpt.com",
    "whatsapp": "https://web.whatsapp.com",
    "github": "https://github.com",
    "stackoverflow": "https://stackoverflow.com",
}


def _chrome_controller():
    """Return a Chrome browser controller, or clearly report it unavailable."""
    try:
        return webbrowser.get("chrome")
    except webbrowser.Error:
        candidates = [
            os.path.join(os.environ.get("PROGRAMFILES", ""), "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
        ]
        executable = shutil.which("chrome.exe") or next((path for path in candidates if path and os.path.isfile(path)), None)
        return webbrowser.BackgroundBrowser(executable) if executable else None


def resolve_website(value):
    """Resolve a known site alias or validate a plain HTTP(S) URL."""
    value = str(value or "").strip()
    alias = value.casefold().replace(" ", "")
    if alias in WEBSITE_ALIASES:
        return WEBSITE_ALIASES[alias]
    if re.match(r"^[a-z][a-z0-9+.-]*:", value, re.IGNORECASE) and not value.lower().startswith(("https://", "http://")):
        return None
    if not value.lower().startswith(("https://", "http://")):
        value = "https://" + value
    parsed = urlsplit(value)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username or parsed.password):
        return None
    return value


def open_chrome_tabs(destinations):
    """Open up to four user-selected safe web destinations in Chrome tabs."""
    if not isinstance(destinations, (list, tuple)) or not 1 <= len(destinations) <= 4:
        return False, "Choose between one and four websites to open in Chrome."
    urls = [resolve_website(item) for item in destinations]
    if any(url is None for url in urls):
        return False, "I couldn't use one of those website addresses. Use a known site name or an http(s) URL."
    browser = _chrome_controller()
    if browser is None:
        return False, "Google Chrome isn't installed or registered on this computer."
    opened = 0
    for url in urls:
        try:
            if browser.open_new_tab(url):
                opened += 1
        except Exception as error:
            return False, f"Opened {opened} tab(s), but Chrome couldn't open the next one: {error}"
    return opened == len(urls), f"Opened {opened} Chrome tab{'s' if opened != 1 else ''}."


def open_whatsapp_draft(phone_number, message):
    """Open a WhatsApp message draft; the user must review and press Send."""
    digits = "".join(character for character in str(phone_number or "") if character.isdigit())
    if not 8 <= len(digits) <= 15:
        return False, "Add the recipient's full WhatsApp phone number, including country code."
    message = str(message or "").strip()
    if not message or len(message) > 2000:
        return False, "The WhatsApp draft must contain 1–2,000 characters."
    url = f"https://wa.me/{digits}?text={quote(message, safe='')}"
    return open_chrome_tabs([url])


# =========================================================
# WEBSITES
# =========================================================

WEBSITES = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "gmail": "https://mail.google.com",
}


def open_website(website):
    website = website.lower().strip()

    if website not in WEBSITES:
        return False, f"I don't know that website yet."

    try:
        webbrowser.open(WEBSITES[website])
        return True, f"Opening {website}."

    except Exception as error:
        return False, f"I couldn't open {website}: {error}"


# =========================================================
# APPLICATIONS
# =========================================================

APPS = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",

    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",

    "spotify": "spotify.exe",

    "apple music": "AppleMusic.exe",

    "valorant": "valorant.exe",

    "smart connect": "SmartConnect.exe",
}


# =========================================================
# OPEN APPLICATION
# =========================================================

def open_app(app_name):

    app_name = app_name.lower().strip()

    if app_name in {"valo", "valorant"}:
        riot_client_paths = [
            os.path.join(os.environ.get("PROGRAMFILES", ""), "Riot Games", "Riot Client", "RiotClientServices.exe"),
            os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "Riot Games", "Riot Client", "RiotClientServices.exe"),
            r"C:\Riot Games\Riot Client\RiotClientServices.exe",
        ]
        riot_client = next((path for path in riot_client_paths if path and os.path.isfile(path)), None)
        if riot_client:
            try:
                subprocess.Popen([
                    riot_client, "--launch-product=valorant", "--launch-patchline=live",
                ], close_fds=True)
                return True, "Opening VALORANT through Riot Client."
            except OSError as error:
                return False, f"Riot Client couldn't start VALORANT: {error}"

    if app_name not in APPS:
        return False, f"I don't know how to open {app_name} yet."

    program = APPS[app_name]

    try:

        if program == "chrome.exe":
            candidates = [
                os.path.join(os.environ.get("PROGRAMFILES", ""), "Google", "Chrome", "Application", "chrome.exe"),
                os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "Google", "Chrome", "Application", "chrome.exe"),
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
            ]
            executable = shutil.which(program) or next((path for path in candidates if path and os.path.isfile(path)), None)
            if executable:
                subprocess.Popen([executable], close_fds=True)
                return True, "Opening Chrome."
            try:
                os.startfile("chrome")
                return True, "Opening Chrome."
            except OSError:
                return False, "I couldn't find Chrome on this computer."

        executable = shutil.which(program)
        if executable:
            subprocess.Popen([executable], close_fds=True)
            return True, f"Opening {app_name}."

        # Don't report success for a missing executable: cmd can exit cleanly
        # even though the requested application never appeared.
        if os.name == "nt":
            try:
                os.startfile(program)
                return True, f"Opening {app_name}."
            except OSError:
                pass
        return False, f"I couldn't find {app_name} installed or in the Start Menu."

    except Exception as error:

        return False, f"I couldn't open {app_name}: {error}"


# =========================================================
# AVAILABLE APPLICATIONS
# =========================================================

def available_apps():
    return list(APPS.keys())
