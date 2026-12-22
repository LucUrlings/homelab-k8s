# Temporary rollback for the media migration

Keep this server running while switching the three media apps to [local storage](../../../docs/media.md). The retained `*-library` volumes use this service. The new `*-library-local` volumes use the same folders on the NUC directly.

Only retire the server once the direct mounts and imports are verified, and there are no remaining clients. Keep the media tree and the private recovery directory on disk untouched.
