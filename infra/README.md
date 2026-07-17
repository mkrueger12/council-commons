# Production Infrastructure

`infra/terraform` provisions the GCP data plane, runtime identities, Cloud Run services and job,
daily direct Scheduler trigger, secret references, and observability access. It intentionally does
not provision Pub/Sub because V1 has one synchronous scheduler-to-job dispatch path.

Terraform owns service configuration and ignores only deployed image references. The first apply
uses Google's public Cloud Run hello image so Artifact Registry does not need to contain an image
before infrastructure exists. `cloudbuild.yaml` then validates the locked environment, builds and
pushes all three images, applies checksum-guarded BigQuery migrations, and deploys application
revisions. The daily schedule starts paused; unpause it only after the worker image and regional
media probe pass. No credentials or secret payloads belong in Terraform state or build substitutions.

```bash
terraform -chdir=infra/terraform init
terraform -chdir=infra/terraform plan -var-file=terraform.tfvars
terraform -chdir=infra/terraform apply -var-file=terraform.tfvars
terraform -chdir=infra/terraform output -raw cloud_build_submit_command
```

Run the emitted build command from the repository root after the documented API, Streamlit, and
worker entrypoints exist. It includes substitutions for the actual Terraform-managed names, region,
dataset, bucket, and service accounts. Manual invocations can use the defaults or pass matching
substitutions as described in `docs/operations.md`.
