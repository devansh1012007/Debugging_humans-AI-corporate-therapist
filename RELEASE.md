# MindSpace preview release process

MindSpace is not production-ready. Future releases are software previews only.

1. Resolve and review security blockers in Django settings, API authentication, frontend API configuration, and secret management.
2. Confirm tests pass using synthetic data only.
3. Update `CHANGELOG.md` with known issues and deployment limitations.
4. Push a SemVer preview tag:

   ```bash
   git tag -a v2.2.0-preview.1 -m "MindSpace v2.2.0 preview 1"
   git push origin v2.2.0-preview.1
   ```

The release workflow runs the Django and AI-service tests, publishes separate preview images to GHCR, and creates a GitHub prerelease. It does not perform a public deployment. Never publish employee or health information in test fixtures or release artifacts.
