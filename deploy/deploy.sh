#!/usr/bin/env bash
# Deploy the orchestrator as a Cloud Run Job and schedule it weekly, after the Monday LinkedIn pull.
# Usage: PROJECT_ID=my-proj REGION=us-central1 OUTPUT_BUCKET=gs://my-bucket/bandit \
#        LINKEDIN_AD_ACCOUNT_ID=123 BQ_SOURCE_TABLE=my-proj.linkedin.COMPANIES_INTELLIGENCE_ACCOUNT_PROD \
#        CDP_DATASET=my-proj.bandit_cdp ./deploy/deploy.sh
# SOURCE defaults to bigquery (read the existing snapshot table). SOURCE=linkedin calls the API
# directly and needs the linkedin-access-token secret.
set -euo pipefail

: "${PROJECT_ID:?}" "${REGION:=us-central1}" "${OUTPUT_BUCKET:?}" "${LINKEDIN_AD_ACCOUNT_ID:?}"
JOB="${JOB:-bandit-orchestrator}"
SA="${SA:-bandit-orchestrator@${PROJECT_ID}.iam.gserviceaccount.com}"
# The Company Intelligence snapshot is pulled weekly on Mondays, so run once a week after it lands.
# Default Monday 12:00; set SCHEDULE to a later time if the pull finishes after that.
SCHEDULE="${SCHEDULE:-0 12 * * 1}"
TZ_NAME="${TZ_NAME:-America/Toronto}"
SOURCE="${SOURCE:-bigquery}"

# One-time setup (safe to re-run):
#   gcloud iam service-accounts create bandit-orchestrator --project "$PROJECT_ID"
#   (SOURCE=linkedin only) printf '%s' "$TOKEN" | gcloud secrets create linkedin-access-token --data-file=- --project "$PROJECT_ID"
#   grant $SA: roles/secretmanager.secretAccessor, roles/storage.objectAdmin on the bucket,
#              roles/bigquery.dataEditor + roles/bigquery.jobUser, roles/run.invoker (for the scheduler)

# "@" separates variables (gcloud's ^@^ escape) so LOOKBACK_WINDOWS can keep its commas.
ENV_VARS="SOURCE=${SOURCE}@LINKEDIN_AD_ACCOUNT_ID=${LINKEDIN_AD_ACCOUNT_ID}@OUTPUT_DIR=${OUTPUT_BUCKET}"
ENV_VARS+="@LOOKBACK_WINDOWS=${LOOKBACK_WINDOWS:-LAST_7_DAYS,LAST_30_DAYS,LAST_90_DAYS}"
ENV_VARS+="@CONTROL_PCT=${CONTROL_PCT:-0.15}@POLICY=${POLICY:-rules}"
: "${CDP_DATASET:?CDP_DATASET (project.dataset) is required: every run is recorded there}"
ENV_VARS+="@CDP_DATASET=${CDP_DATASET}@CDP_LOCATION=${CDP_LOCATION:-US}@RUN_BY=cloud-run:${JOB}"
GIT_SHA="$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
ENV_VARS+="@GIT_SHA=${GIT_SHA}"
if [[ -n "${BQ_REPORT_TYPE:-}" ]]; then ENV_VARS+="@BQ_REPORT_TYPE=${BQ_REPORT_TYPE}"; fi
SECRET_ARGS=()
if [[ "$SOURCE" == "bigquery" ]]; then
  : "${BQ_SOURCE_TABLE:?SOURCE=bigquery needs BQ_SOURCE_TABLE}"
  ENV_VARS+="@BQ_SOURCE_TABLE=${BQ_SOURCE_TABLE}"
elif [[ "$SOURCE" == "linkedin" ]]; then
  SECRET_ARGS=(--set-secrets "LINKEDIN_ACCESS_TOKEN=linkedin-access-token:latest")
fi

gcloud run jobs deploy "$JOB" \
  --project "$PROJECT_ID" --region "$REGION" \
  --source . \
  --service-account "$SA" \
  --set-env-vars "^@^${ENV_VARS}" \
  ${SECRET_ARGS[@]+"${SECRET_ARGS[@]}"} \
  --tasks 1 --max-retries 1 --task-timeout 30m --memory 1Gi

URI="https://run.googleapis.com/v2/projects/${PROJECT_ID}/locations/${REGION}/jobs/${JOB}:run"
if gcloud scheduler jobs describe "${JOB}-weekly" --project "$PROJECT_ID" --location "$REGION" >/dev/null 2>&1; then
  gcloud scheduler jobs update http "${JOB}-weekly" --project "$PROJECT_ID" --location "$REGION" \
    --schedule "$SCHEDULE" --time-zone "$TZ_NAME" --uri "$URI" --http-method POST \
    --oauth-service-account-email "$SA"
else
  gcloud scheduler jobs create http "${JOB}-weekly" --project "$PROJECT_ID" --location "$REGION" \
    --schedule "$SCHEDULE" --time-zone "$TZ_NAME" --uri "$URI" --http-method POST \
    --oauth-service-account-email "$SA"
fi
echo "Deployed $JOB. Run now: gcloud run jobs execute $JOB --project $PROJECT_ID --region $REGION"
