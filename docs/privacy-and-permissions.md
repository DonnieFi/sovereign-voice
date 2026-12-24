# Voice privacy and permissions

Treat the puck as a shared microphone. The signed-in HA account, bound by the Gateway to a separate conversation, is the only voice identity used here for member-specific reads. A speaker label remains a hint. Calendar writes retain independent approval rules. Never grant generic shell, filesystem or private session access through the shared speaker.

The optional HA companion sensor needs the current HA context ID, device ID, source timestamp and an enforced result. A recent timestamp alone is insufficient. A tee-local turn ID prevents duplicate reporting but cannot bind an HA request. For this diagnostic package leave the sensor unset.

[Speaker replies](speaker-replies.md) use a separate per-question match. A spoken name or visible ring colour can identify a person to others nearby, and the speech cache may retain the greeting. Obtain consent before enrollment. Keep the private mapping, key and enrollment data out of source control. Do not use these cues as authentication.

Keep enrollment local. Restrict the tee and Piper to trusted HA traffic. Set CAPTURE_USER only during a consented enrollment window, then clear it and restart the tee. Check that new requests create no WAV files. Remove raw recordings after verification. To remove a voiceprint, stop enrollment, remove the corresponding model/user NPY and JSON files from the private enrollment directory and verify the enrolled list. Account for backups and optional secondary models.

Treat recordings, event logs, URLs, firmware binaries and voiceprints as private. Keep only the minimum diagnostic window and remove it after testing. Store rollback images with hashes in restricted storage. Never publish provisioned firmware or secrets.
