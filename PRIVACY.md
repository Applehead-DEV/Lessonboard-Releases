# Lessonboard privacy policy

This policy covers Lessonboard 0.2.0 for Windows and Linux.

## Lessons and local files

Lessonboard saves projects and PDF exports to locations you choose. It stores preferences, the last folder you used, recovery copies and caches in your operating system’s user folders. Recovery copies can contain unsaved work. A folder managed by a cloud sync service may be copied to other devices by that service.

The app does not require a Lessonboard account or send usage analytics to the maintainer. It does not automatically upload your lessons. A saved project can include imported material and images of browser or calculator content. Review what is visible before sharing a lesson or PDF.

## Network access

- Opening a browser block connects to [DuckDuckGo](https://duckduckgo.com/privacy). Address bar searches send your query there. Visiting a website or using a web service sends requests to that service and may load content from other providers.
- Opening a calculator connects to [Desmos](https://www.desmos.com/privacy). Treat equations and other information entered there as information shared with that service.
- Windows uses [Microsoft Edge WebView2](https://privacy.microsoft.com/privacystatement) in InPrivate mode. Linux uses a temporary WebKit browsing session. These modes do not hide your network address from sites you visit.
- Selecting **Check for Updates** contacts [GitHub](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement) and sends the installed version in the request header. If you approve an update, the app requests a package for your platform. These requests do not include lesson content.

These providers receive normal network information such as your IP address. Their own privacy policies apply. Use the offline teaching tools and skip update checks if you do not want these connections.

## Removing the app

Back up your projects and any recovery copies you want to keep. On Windows, close the app and remove the extracted Lessonboard folder. Local settings, WebView2 data and recovery copies may remain under `%LOCALAPPDATA%\Lessonboard`. On Linux, remove the AppImage and any backup ending in `.previous`. If you registered the launcher, remove its desktop entry, MIME definition and icon as described in the [removal guide](REMOVE.md). Uninstalling the app does not require deleting your lessons.
