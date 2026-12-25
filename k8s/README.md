# Deploy to namespace bcs
1. `docker login hub.neyduetewa.gov.bt -u <your-harbor-user>` (password from GovTech; never commit it)
2. Build and push. The production Dockerfiles now pin `linux/amd64`, so a plain `docker build` is right even on Apple Silicon
   (an arm64 image makes the pod crash at once with exit code 255, `exec format error`). Use a new tag each time:
   `docker build --platform linux/amd64 -f backend/Dockerfile.prod -t hub.neyduetewa.gov.bt/bicma-backend/bicma:v1 backend && docker push ...`
   `docker build --platform linux/amd64 -f frontend/Dockerfile.prod -t hub.neyduetewa.gov.bt/bicma-complaint-system/bicma-complaint-system:v1 frontend && docker push ...`
3. Create the secrets with `kubectl create secret ... -n bcs`: `harbor-secret` (login for hub.neyduetewa.gov.bt: `kubectl create secret docker-registry harbor-secret --docker-server=hub.neyduetewa.gov.bt ... -n bcs`) and `cms-secrets` with
   - always: POSTGRES_PASSWORD, DJANGO_SECRET_KEY, **FIELD_ENCRYPTION_KEY** (see docs/ENCRYPTION.md: back it up, the encrypted data cannot be read without it),
     BICMA_ADMIN_EMAIL, BICMA_ADMIN_PASSWORD, EMAIL_HOST_USER, EMAIL_HOST_PASSWORD, DEFAULT_FROM_EMAIL
   - OWASP ZAP scans: **ZAP_API_KEY** (a long random value; 70-zap.yaml and the backend both read it)
   - Bhutan NDI sign-in: **NDI_API_CLIENT_ID, NDI_API_CLIENT_SECRET, NDI_WEBHOOK_TOKEN** (any long random value; NDI sends it back in the Authorization header) (the NDI addresses are in 00-config.yaml, staging values: change them for production)
   - citizen registry (BCRS): BCRS_CLIENT_ID, BCRS_CLIENT_SECRET (or BCRS_API_TOKEN)
   - employee directory (ZESt): ZEST_CLIENT_ID, ZEST_CLIENT_SECRET (its address and token URL are in 00-config.yaml),
   - SMS gateway token, if it needs one: SMS_API_TOKEN (the address is SMS_API_URL in 00-config.yaml)
   - optional: GITHUB_TOKEN, SONARQUBE_TOKEN, ZAP_API_KEY (the Security scan and Solve button can also take these in Settings)

   Example: `kubectl create secret generic cms-secrets -n bcs --from-literal=POSTGRES_PASSWORD=... --from-literal=FIELD_ENCRYPTION_KEY=... --from-literal=NDI_API_CLIENT_ID=... --from-literal=NDI_API_CLIENT_SECRET=... --from-literal=NDI_WEBHOOK_TOKEN=...` (add the other names the same way; never commit the values).
   Network: the backend pod must reach NDI (HTTPS 443 to the NDI_API_HOST and NDI_API_AUTH_ENDPOINT hosts) and the citizen registry. NDI must also reach us: NDI_WEBHOOK_URL (POST /api/auth/ndi/webhook/) has to be public (public DNS + TLS); then run `python manage.py ndi_register_webhook` once. Ask GovTech to allow this egress if a NetworkPolicy or firewall blocks it.
4. `kubectl apply -f k8s/` (files: 00-config, 10-database, 20-backend, 30-frontend, 40-ingress, 50-scheduler, 60-clamav, 70-zap; each can also be applied on its own).
   The ClamAV pod needs about 2 GB and a few minutes on first start. When it is Ready, change CLAMAV_REQUIRED to "1" in 00-config.yaml and re-apply so uploads are refused if the scanner is down.
5. Background jobs (API checks, email retries, SLA alerts, security scans, log cleanup, shrinking pictures of resolved complaints) run in the `cms-scheduler` pod (50-scheduler.yaml); no CronJobs are needed.
