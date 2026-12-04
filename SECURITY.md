# Security and Privacy

Do not publish patient records, personal names, identity numbers, private contact details, local profile paths, API keys, tokens, private keys, credential stores or machine logs in issues, pull requests, screenshots or release attachments.

This project contains no maintainer service account. Configure your own legitimate API service locally. Public provider URLs and integration code are not credentials.

If a real credential is exposed, revoke or rotate it with its issuer first. Removing a line does not invalidate it or erase historical copies. Do not paste it into a bug report or test it against a third-party service.

Report only the affected path, commit or asset URL and information category through a private channel or GitHub private vulnerability reporting where available. Never attach the sensitive value.

Publication checks cover reachable source history, release archives, model metadata and compiled files. Source scans alone do not prove that a binary contains no private information. Rebuild release binaries with path remapping and inspect model metadata without executing constructors.

Before publishing, run `python tools/test_publication_guard.py` and `python tools/check_public_export.py --history`. Use a GitHub no-reply commit email and an account alias instead of a private local profile name. The history check rejects personal commit email addresses. Keep local data and credentials outside the repository.

Previously downloaded copies, forks and external caches cannot be guaranteed to disappear. After a privacy-history reissue, use the clean history; do not merge or re-push a pre-cleanup clone.
