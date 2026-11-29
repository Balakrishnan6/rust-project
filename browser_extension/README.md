# Browser domain extension

The extension sends only the hostname of the active Chrome/Edge tab to `127.0.0.1:8765` while the desktop tracker has an active session. It never sends URL paths, search text, page titles, or page contents. The desktop app validates and stores only domain names.

## Install in Chrome

1. Start the Laptop Usage Tracker desktop app.
2. Open `chrome://extensions`.
3. Turn on **Developer mode**.
4. Select **Load unpacked** and choose this `browser_extension` folder.

## Install in Edge

1. Start the Laptop Usage Tracker desktop app.
2. Open `edge://extensions`.
3. Turn on **Developer mode**.
4. Select **Load unpacked** and choose this `browser_extension` folder.

Website events are accepted only from a Chrome/Edge extension origin and only while the desktop tracking session is active.

The extension checks the current active tab once per minute as well, so it can notice when a desktop session starts while a tab is already open.
