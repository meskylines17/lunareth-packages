# Policy

`allowed-source-hosts.txt` is the allowlist of original source download hosts.
Only HTTPS URLs whose hostname matches an entry are accepted by validation and
fetching. Redirects are followed only when they remain HTTPS.

Adding a host requires a reviewed pull request. Package recipes must not bypass
the lock or allowlist by pointing at local host files or unlisted mirrors.
