# Cloudflare laptop demo retired

On 10 November 2026, the previous Cloudflare Quick Tunnel process was verified by its saved process ID, executable name and start time, then stopped at the user's request. Its ignored local state file now records `active=false` and no active URL. The former `trycloudflare.com` address is no longer the deployment path.

There were no custom DNS records, router forwarding rules, public/static IP changes or Windows tunnel service to undo. The setup was an outbound temporary tunnel to the earlier localhost API on port 8000. Local Docker containers and their data were not deleted. The downloaded executable remains in ignored `.artifacts/deployment-tools/` and is not started by the updated workflow.

The GitHub laptop deployment job has been removed from `.github/workflows/api.yml`. The old runner registration and deployment helper files are retained but are no longer required; no runner credentials were copied into the project. The earlier repository setting `DEPLOY_ENABLED=false` is no longer used by the new workflow.

Use [local frontend instructions](frontend.md) to test through uv, and the [Vercel setup guide](vercel-deployment.md) for an independently hosted public HTTPS URL. The verified hosted app is now https://signature-detection-six.vercel.app, with Swagger at /docs.
