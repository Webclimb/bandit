#!/usr/bin/env bash
# Deploy the orchestrator as a Cloud Run Job and schedule it daily.
# Usage: PROJECT_ID=my-proj REGION=us-central1 OUTPUT_BUCKET=gs://my-bucket/bandit \
#        LINKEDIN_AD_ACCOUNT_ID=123 BQ_DATASET=my-proj.bandit ./deploy/deploy.sh
set -euo pipefail

: "${PROJECT_ID:?}" "${REGION:=us-central1}" "${OUTPUT_BUCKET:?}" "${LINKEDIN_AD_ACCOUNT_ID:?}"
JOB="${JOB:-bandit-orchestrator}"
SA="${SA:-bandit-orchestrator@${PROJECT_ID}.iam.gserviceaccount.com}"
SCHEDULE="${SCHEDULE:-0 6 * * *}"   # daily 06:00
TZ_NAME="${TZ_NAME:-America/Toronto}"
SOURCE="${SOURCE:-linkedin}"

# One-time setup (safe to re-run):
#   gcloud iam service-accounts create bandit-orchestrator --project "$PROJECT_ID"
#   printf '%s' "$TOKEN" | gcloud secrets create linkedin-access-token --data-file=- --project "$PROJECT_ID"
#   grant $SA: roles/secretmanager.secretAccessor, roles/storage.objectAdmin on the bucket,
#              roles/bigquery.dataEditor + roles/bigquery.jobUser, roles/run.invoker (for the scheduler)

# "@" separates variables (gcloud's ^@^ escape) so LOOKBACK_WINDOWS can keep its commas.
ENV_VARS="SOURCE=${SOURCE}@LINKEDIN_AD_ACCOUNT_ID=${LINKEDIN_AD_ACCOUNT_ID}@OUTPUT_DIR=${OUTPUT_BUCKET}"
ENV_VARS+="@LOOKBACK_WINDOWS=${LOOKBACK_WINDOWS:-LAST_7_DAYS,LAST_30_DAYS,LAST_90_DAYS}"
ENV_VARS+="@CONTROL_PCT=${CONTROL_PCT:-0.15}@POLICY=${POLICY:-rules}"
if [[ -n "${BQ_DATASET:-}" ]]; then ENV_VARS+="@BQ_DATASET=${BQ_DATASET}"; fi

gcloud run jobs deploy "$JOB" \
  --project "$PROJECT_ID" --region "$REGION" \
  --source . \
  --service-account "$SA" \
  --set-env-vars "^@^${ENV_VARS}" \
  --set-secrets "LINKEDIN_ACCESS_TOKEN=linkedin-access-token:latest" \
  --tasks 1 --max-retries 1 --task-timeout 30m --memory 1Gi

URI="https://run.googleapis.com/v2/projects/${PROJECT_ID}/locations/${REGION}/jobs/${JOB}:run"
if gcloud scheduler jobs describe "${JOB}-daily" --project "$PROJECT_ID" --location "$REGION" >/dev/null 2>&1; then
  gcloud scheduler jobs update http "${JOB}-daily" --project "$PROJECT_ID" --location "$REGION" \
    --schedule "$SCHEDULE" --time-zone "$TZ_NAME" --uri "$URI" --http-method POST \
    --oauth-service-account-email "$SA"
else
  gcloud scheduler jobs create http "${JOB}-daily" --project "$PROJECT_ID" --location "$REGION" \
    --schedule "$SCHEDULE" --time-zone "$TZ_NAME" --uri "$URI" --http-method POST \
    --oauth-service-account-email "$SA"
fi
echo "Deployed $JOB. Run now: gcloud run jobs execute $JOB --project $PROJECT_ID --region $REGION"
