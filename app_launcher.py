import subprocess
import csv
import threading
import time


_APP_CACHE_SECONDS = 60
_APP_CACHE_LOCK = threading.Lock()
_APP_CACHE = None
_APP_CACHE_TIME = 0.0


def get_installed_apps(refresh=False):
    """Get Windows Start Menu apps and their AppIDs."""
    global _APP_CACHE, _APP_CACHE_TIME

    with _APP_CACHE_LOCK:
        now = time.monotonic()
        if (_APP_CACHE is not None and not refresh
                and now - _APP_CACHE_TIME < _APP_CACHE_SECONDS):
            return [dict(app) for app in _APP_CACHE]
        command = [
            "powershell",
            "-NoProfile",
            "-Command",
            "Get-StartApps | Select-Object Name,AppID | ConvertTo-Csv -NoTypeInformation"
        ]

        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=8,
                creationflags=subprocess.CREATE_NO_WINDOW
            )
            if result.returncode != 0:
                raise subprocess.SubprocessError(result.stderr.strip() or "Get-StartApps failed")

            apps = []
            for line in result.stdout.splitlines()[1:]:
                parts = list(csv.reader([line]))[0]
                if len(parts) >= 2:
                    apps.append({"name": parts[0], "app_id": parts[1]})

            _APP_CACHE = [dict(app) for app in apps]
            _APP_CACHE_TIME = time.monotonic()
            return [dict(app) for app in apps]
        except Exception as error:
            print(f"[APP DISCOVERY ERROR] {error}")
            return [dict(app) for app in (_APP_CACHE or [])]


def normalize_name(text):
    """Normalize an app name for flexible matching."""

    return "".join(
        char.lower()
        for char in text
        if char.isalnum()
    )


def find_app(query):
    """Find an installed app using flexible name matching."""

    query_normalized = normalize_name(query)
    if not query_normalized:
        return None

    apps = get_installed_apps()

    # Exact normalized match
    for app in apps:
        app_normalized = normalize_name(app["name"])

        if app_normalized == query_normalized:
            return app

    # Query contained in app name
    for app in apps:
        app_normalized = normalize_name(app["name"])

        if query_normalized in app_normalized:
            return app

    # App name contained in query
    for app in apps:
        app_normalized = normalize_name(app["name"])

        if app_normalized in query_normalized:
            return app

    return None


def launch_app(query):
    """Launch a shortcut or known app first, then fall back to Windows app IDs."""
    query = str(query or "").strip()
    if not normalize_name(query):
        return False, "Tell me which application to open."

    # Prefer the actual installed Start Menu shortcut. Fixed executable aliases
    # can silently succeed through cmd.exe even when the app is not installed.
    try:
        from tools.app_finder import launch_app as launch_shortcut
        success, result = launch_shortcut(query)
        if success:
            return True, result
    except Exception as error:
        result = f"Start Menu lookup failed: {error}"

    # Keep built-in aliases as a fallback for classic Windows apps.
    try:
        from tools.apps import open_app as launch_known_app
        success, result = launch_known_app(query)
        if success:
            return True, result
    except Exception:
        pass

    app = find_app(query)
    if not app:
        return False, f"I couldn't find an application called {query} in the Start Menu or installed apps."

    try:
        subprocess.Popen(
            [
                "explorer.exe",
                f"shell:AppsFolder\\{app['app_id']}"
            ],
            creationflags=subprocess.CREATE_NO_WINDOW
        )

        return True, f"Opening {app['name']}."

    except Exception as error:
        return False, f"Couldn't launch {app['name']}: {error}"


if __name__ == "__main__":
    success, message = launch_app("chat gpt")
    print(message)
