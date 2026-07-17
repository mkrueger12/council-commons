from packages.civic_domain.config import PersistenceBackend, Settings
from packages.persistence.bigquery import BigQueryRepository
from packages.persistence.contracts import Repository
from packages.persistence.local_json import LocalJsonRepository


def repository_from_settings(settings: Settings) -> Repository:
    if settings.persistence_backend is PersistenceBackend.LOCAL:
        return LocalJsonRepository(settings.local_data_path)
    if settings.gcp_project is None:
        msg = "COUNCIL_GCP_PROJECT is required for the BigQuery persistence backend"
        raise ValueError(msg)
    return BigQueryRepository(
        project=settings.gcp_project,
        dataset=settings.bigquery_dataset,
        location=settings.gcp_location,
    )
