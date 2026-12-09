# Deployment status and blockers

## Current status

MindSpace is an experimental prototype. CI can test the Django and AI-service code and build preview containers. The release workflow publishes images only for explicit preview tags.

**There is no approved production deployment workflow.** The current source snapshot includes development-only Django settings (`DEBUG = True`, wildcard `ALLOWED_HOSTS`), an unauthenticated AI service, and a hard-coded frontend tunnel URL. These issues must be fixed and reviewed before internet exposure.

## Requirements before staging

- Move secrets and database credentials to a deployment secret manager.
- Set `DEBUG=False` and define a strict host allowlist.
- Configure HTTPS, secure cookies, CSRF/CORS allowlists, and production static assets.
- Authenticate and authorize every AI-service request; keep it private behind the application network.
- Replace the hard-coded frontend API endpoint with environment-specific configuration.
- Review access controls and data minimization for user and organizational data.
- Use synthetic data until privacy and security reviews are complete.

## Why automatic production deployment is disabled

This application explores workplace wellbeing and could process highly sensitive personal information. Publishing a container does not approve a deployment. Human review and separate security/privacy sign-off are required before real-user use.

For local development, see [`docker-compose.yml`](docker-compose.yml) and the README.
