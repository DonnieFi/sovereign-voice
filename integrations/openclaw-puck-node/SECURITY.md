# Security and reporting

Experimental, not a qualified production voice or native ESP node integration.
No shell, arbitrary HA entity/service, media URL, camera or raw audio interface
is exposed. A recognized speaker is not an authenticated household administrator.

Credentials belong only in the node host's protected secret environment. Do not
log them, put them in firmware/repository files, or provide them as command
parameters. The HA token may be more powerful than this plugin's command surface.
Use explicit device and command approval plus a restricted official node host.

Do not publish secrets, private hostnames, LAN addresses, household audio,
camera pictures or private conversations in bug reports. Stop using an affected
preview and use its release maintainer's verified private reporting channel.
A maintainer/reporting URL must be established before registry publication;
there is no invented support address in this source preview.

Abort/timeout/revocation does not prove a previously submitted HA action did not
execute. Never automatically retry a side-effecting request after an unknown
receipt. TLS certificate verification and global Gateway authorization remain on.
