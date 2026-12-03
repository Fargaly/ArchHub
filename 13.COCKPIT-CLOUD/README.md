# 13.COCKPIT-CLOUD

The ArchHub cloud service and the Cockpit admin panel. Live at https://api.archhub.io.

| Folder | What it is |
|---|---|
| [cloud_backend/](cloud_backend/) | The FastAPI cloud service: accounts and sign-in, billing, Brain sync, the MCP door, community, feedback and the model relay. |
| [cloud_backend/cockpit_assets/](cloud_backend/cockpit_assets/) | The Cockpit admin panel (users, community, billing, feedback) served by the cloud. |
| [cloud_backend/tests/](cloud_backend/tests/) | The cloud service tests. |

Deploy with `cloud_backend/deploy.ps1`; it builds from the repository root using
`cloud_backend/Dockerfile`, `cloud_backend/fly.toml` and `cloud_backend/dockerignore.txt`.
The desktop Cockpit view is in `11.ARCHHUB-APP/01.APP/nodelang/studio/cockpit.html` and reads the same sources.
