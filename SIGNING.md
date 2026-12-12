# Code signing policy

**Lessonboard 0.1.0 Preview is unsigned.** The project is preparing to apply for free Windows code signing through [SignPath Foundation](https://signpath.org/). No certificate has been issued to this project. Published SHA-256 checksums help detect corrupted files but do not identify the publisher.

## Proposed signing process

The individual maintainer, [Applehead-DEV](https://github.com/Applehead-DEV), is responsible for committing changes, reviewing contributions and manually approving signing requests. Each reviewer and approver must use multi-factor authentication for GitHub and SignPath.

The initial request covers only the Windows launcher (`Lessonboard.exe`). GitHub Actions must build it from the published source and build scripts. The separate browser library (`lessonweb.dll`) links Microsoft’s WebView2 loader and is outside the proposed signing scope. Third-party binaries must retain their own signatures and licenses. Each release requires a separate approval.

If the application is approved, releases signed through this program will carry the following attribution.

> Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by [SignPath Foundation](https://signpath.org/)

See the [privacy policy](PRIVACY.md) and [removal guide](REMOVE.md).
